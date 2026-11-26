"""Record database row fingerprints without exporting credentials or row content."""

from django.db import connection

from environments.models import Environment


def snapshot():
    groups = {"audit": {}, "tasks": {}, "history": {}, "configuration": {}}
    with connection.cursor() as cursor:
        for table in sorted(connection.introspection.table_names(cursor)):
            if table.startswith("audit_"):
                group = "audit"
            elif table.startswith("task_processor_"):
                group = "tasks"
            elif "_historical" in table:
                group = "history"
            elif table.startswith(("features_", "multivariate_", "feature_versioning_", "segments_", "environments_", "identities_")):
                group = "configuration"
            else:
                continue
            quoted = connection.ops.quote_name(table)
            cursor.execute(f"SELECT md5(to_jsonb(t)::text) FROM {quoted} AS t ORDER BY 1")
            groups[group][table] = [row[0] for row in cursor.fetchall()]
    absent = [group for group, tables in groups.items() if not tables]
    if absent:
        raise RuntimeError(f"Missing S2 snapshot categories: {', '.join(absent)}")
    return {
        "tables": groups,
        "environment_updated_at": {
            str(pk): stamp.isoformat()
            for pk, stamp in Environment.objects.order_by("pk").values_list("pk", "updated_at")
        },
    }


def changed_tables(before, after):
    return {
        group: {
            table: {"before_count": len(rows), "after_count": len(after["tables"][group][table])}
            for table, rows in tables.items() if rows != after["tables"][group][table]
        }
        for group, tables in before["tables"].items()
    }
