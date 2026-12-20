from rest_framework.views import exception_handler


def chairound_exception_handler(exc, context):
    response = exception_handler(exc, context)
    if response is None:
        return None

    data = response.data
    code = getattr(exc, "default_code", "error")
    detail = "Request failed."
    fields = {}

    if isinstance(data, dict):
        if "detail" in data:
            detail = str(data["detail"])
            if hasattr(data["detail"], "code"):
                code = str(data["detail"].code)
        else:
            code = "validation_error"
            detail = "Please check the highlighted fields."
            for k, v in data.items():
                fields[k] = [str(item) for item in (v if isinstance(v, list) else [v])]
    elif isinstance(data, list):
        detail = str(data[0]) if data else detail

    response.data = {
        "code": code,
        "detail": detail,
        "fields": fields,
    }
    return response
