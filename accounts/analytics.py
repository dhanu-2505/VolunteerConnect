from datetime import timezone

from django.db.models.functions import TruncDate, TruncMonth


def date_bucket(field_name, granularity):
    if granularity == "month":
        return TruncMonth(field_name, tzinfo=timezone.utc)
    if granularity == "day":
        return TruncDate(field_name, tzinfo=timezone.utc)
    raise ValueError(f"Unsupported date bucket granularity: {granularity}")


def format_date_bucket(value, granularity):
    date_format = {"month": "%Y-%m", "day": "%Y-%m-%d"}.get(granularity)
    if date_format is None:
        raise ValueError(f"Unsupported date bucket granularity: {granularity}")
    return value.strftime(date_format)
