import json
from urllib.parse import parse_qs
from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.contrib.auth import get_user_model

from .models import Group, Membership, Poll
from .poll_service import build_poll_state


class GroupPollConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        self.group_code = self.scope["url_route"]["kwargs"]["code"].upper()
        self.ws_group_name = f"tea_group_{self.group_code}"
        user = self.scope.get("user")

        # Support mobile JWT auth via ?token=<access_jwt> alongside web session cookie
        if not user or not user.is_authenticated:
            qs = parse_qs((self.scope.get("query_string") or b"").decode("utf-8"))
            token = (qs.get("token") or [""])[0].strip()
            if token:
                user = await self._get_user_from_jwt(token)

        if not user or not user.is_authenticated:
            await self.close(code=4001)
            return

        is_member = await self._check_membership(user.id)
        if not is_member:
            await self.close(code=4003)
            return

        await self.channel_layer.group_add(self.ws_group_name, self.channel_name)
        await self.accept()

        state = await self._get_latest_state()
        if state:
            await self.send(text_data=json.dumps({"type": "poll_state", "state": state}))

    async def disconnect(self, close_code):
        if hasattr(self, "ws_group_name"):
            await self.channel_layer.group_discard(self.ws_group_name, self.channel_name)

    async def receive(self, text_data=None, bytes_data=None):
        if not text_data:
            return
        try:
            data = json.loads(text_data)
            if data.get("type") == "ping":
                await self.send(text_data=json.dumps({"type": "pong"}))
        except Exception:
            pass

    async def broadcast_poll_state(self, event):
        await self.send(text_data=json.dumps({
            "type": "poll_state",
            "poll_id": event.get("poll_id"),
            "state": event["state"],
        }))

    async def broadcast_payer_picked(self, event):
        await self.send(
            text_data=json.dumps(
                {
                    "type": "payer_picked",
                    "poll_id": event.get("poll_id"),
                    "event": event.get("event", "payer_picked"),
                    "state": event["state"],
                    "pick": event["pick"],
                    "spinner": event["pick"].get("spinner") if isinstance(event.get("pick"), dict) else None,
                }
            )
        )

    async def split_event(self, event):
        await self.send(text_data=json.dumps(event))

    async def poll_update(self, event):
        await self.send(text_data=json.dumps(event))

    @database_sync_to_async
    def _get_user_from_jwt(self, raw_token: str):
        try:
            from rest_framework_simplejwt.tokens import AccessToken
            validated = AccessToken(raw_token)
            user_id = validated.get("user_id")
            if not user_id:
                return None
            return get_user_model().objects.filter(pk=user_id, is_active=True).first()
        except Exception:
            return None

    @database_sync_to_async
    def _check_membership(self, user_id: int) -> bool:
        return Membership.objects.filter(
            group__code=self.group_code, user_id=user_id, active=True
        ).exists()

    @database_sync_to_async
    def _get_latest_state(self):
        group = Group.objects.filter(code=self.group_code).first()
        if not group:
            return None
        poll = group.polls.filter(status=Poll.Status.OPEN).order_by("-date", "-opens_at").first()
        if not poll:
            poll = group.polls.order_by("-date", "-opens_at").first()
        return build_poll_state(poll) if poll else None
