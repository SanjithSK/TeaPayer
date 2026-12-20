from django.conf import settings
from django.http import Http404
from rest_framework.permissions import BasePermission, IsAuthenticated as DRFIsAuthenticated
from tea.models import Group, Membership

IsAuthenticated = DRFIsAuthenticated


class IsSuperuser(BasePermission):
    """Return 404 for anyone who is not an authenticated superuser."""

    def has_permission(self, request, view):
        if not (request.user and request.user.is_authenticated and request.user.is_superuser):
            raise Http404()
        return True


class IsSuperuserOrDebug(BasePermission):
    def has_permission(self, request, view):
        if settings.DEBUG:
            return True
        if not (request.user and request.user.is_authenticated and request.user.is_superuser):
            raise Http404()
        return True


def get_group_and_membership_or_404(user, code: str) -> tuple[Group, Membership]:
    group = Group.objects.filter(code=code.upper(), is_active=True).first()
    if not group:
        raise Http404()
    membership = (
        Membership.objects.filter(group=group, user=user, active=True)
        .select_related("user__profile")
        .first()
    )
    if not membership:
        raise Http404()
    return group, membership


class IsGroupMember(BasePermission):
    """Cross-group access returns 404."""

    def has_permission(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return False
        code = view.kwargs.get("code")
        if not code:
            return True
        group, membership = get_group_and_membership_or_404(request.user, code)
        request.tea_group = group
        request.tea_membership = membership
        return True


class IsGroupAdmin(IsGroupMember):
    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        membership = getattr(request, "tea_membership", None)
        return bool(membership and membership.role == Membership.Role.ADMIN)


class IsDayPayerOrGroupAdmin(IsGroupMember):
    def has_object_permission(self, request, view, obj):
        membership = getattr(request, "tea_membership", None)
        if not membership:
            return False
        if membership.role == Membership.Role.ADMIN:
            return True
        bill = getattr(obj, "bill", None) or getattr(getattr(obj, "bill_line", None), "bill", None)
        return bool(bill and bill.payer_id == membership.id)
