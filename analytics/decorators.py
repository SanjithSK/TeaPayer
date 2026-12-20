from functools import wraps
from django.http import Http404


def apply_dashboard_security_headers(response):
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["X-Frame-Options"] = "DENY"
    return response


def superuser_required(view_func):
    """
    Allow only authenticated superusers.
    Everyone else (anonymous or non-superuser) receives a 404 so the dashboard's
    existence is never revealed.
    """

    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not (request.user.is_authenticated and request.user.is_superuser):
            raise Http404()
        response = view_func(request, *args, **kwargs)
        return apply_dashboard_security_headers(response)

    return _wrapped
