from django.db.models import CharField, F, Func, Value


def mysql_date_bucket(field_name, format_string):
    return Func(
        F(field_name),
        Value(format_string),
        function="DATE_FORMAT",
        output_field=CharField(),
    )
