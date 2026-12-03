"""The only way a custom part saves anything (written by DoneJi, never by a part).

save, change and remove check what the app's own forms check: who owns a row,
whether this person may touch it, and that every value fits its column. A
part that breaks a rule gets Refused, which the page shows as a message.
"""
import psycopg
import psycopg.errors

import db


class Refused(Exception):
    """Something a person tried that the app does not allow; its words are shown to them."""


class Go:
    """Where the person goes after a post, and the message they see there."""

    def __init__(self, path, message="Saved."):
        self.path = path if isinstance(path, str) and path.startswith("/") and not path.startswith("//") else "/"
        self.message = str(message)[:200]


# Who owns a row of each table a part may save into: (owner column, owner role).
OWNERS = {

}
# How a row is "theirs" for a role that does not run the app: (SQL on alias t, how many %s).
MINE = {

}
# The roles that run the app: they may change any row.
RUNNERS = ("app_owner",)
NOUN = {

}
# The fixed choices of each column that has them: (label, values).
CHOICES = {

}


def _theirs(table, row_id, user):
    if user["role"] in RUNNERS:
        return True
    rule = MINE.get((table, user["role"]))
    if rule is None:
        return False
    sql, n = rule
    return db.query_one("select 1 from " + table + " t where t.id = %s and " + sql, (row_id,) + (user["id"],) * n) is not None


def _typed(table, values, skip=()):
    row, errors = db.row_from_form({k: v for k, v in values.items() if k not in skip}, table, only=[c["column_name"] for c in db.table_columns(table) if c["column_name"] not in ("id", "created_at", *skip)])
    if errors:
        raise Refused(errors[0])
    for column, value in row.items():
        rule = CHOICES.get((table, column))
        if rule and value is not None and value not in rule[1]:
            raise Refused(rule[0] + " must be one of: " + ", ".join(v.replace("_", " ") for v in rule[1]) + ".")
    return row


# The database's own refusals, by the names both real psycopg and the preview's copy of it have.
DB_ERRORS = tuple(c for c in (getattr(psycopg, "Error", None), getattr(psycopg.errors, "Error", None), getattr(psycopg.errors, "DatabaseError", None), ValueError) if isinstance(c, type))


def _saved(run):
    """A rule the database keeps (one of a kind, a link to a real row) is said, never a crash."""
    try:
        return run()
    except DB_ERRORS as err:
        words = str(err).split("\n")[0][:120]
        raise Refused("That could not be saved: " + words + ".")


def save(table, values, user):
    """Adds a row to table from a dictionary of values; returns its id."""
    if table not in NOUN:
        raise Refused("This part may not save there.")
    owner = OWNERS.get(table)
    row = _typed(table, values, skip=(owner[0],) if owner else ())
    if owner:
        field, role = owner
        if user["role"] == role:
            row[field] = user["id"]
        elif values.get(field) not in (None, ""):
            picked = db.query_one("select id from users where id = %s and role = %s", (values.get(field), role))
            if picked is None:
                raise Refused("Pick who this " + NOUN[table] + " is for.")
            row[field] = picked["id"]
        elif user["role"] not in RUNNERS:
            raise Refused("Only its owner can add this " + NOUN[table] + ".")
    made = _saved(lambda: db.insert_from_form(table, row))
    return made["id"] if made else None


def change(table, row_id, values, user):
    """Changes the given values of one row of table, when it is theirs to change."""
    if table not in NOUN:
        raise Refused("This part may not save there.")
    if db.query_one("select id from " + table + " where id = %s", (row_id,)) is None:
        raise Refused("That " + NOUN[table] + " no longer exists.")
    if not _theirs(table, row_id, user):
        raise Refused("That " + NOUN[table] + " is not yours.")
    owner = OWNERS.get(table)
    row = _typed(table, values, skip=(owner[0],) if owner else ())
    known = [c["column_name"] for c in db.table_columns(table)]
    names = [n for n in row if n in known]
    if not names:
        return row_id
    _saved(lambda: db.execute("update " + table + " set " + ", ".join('"%s" = %%s' % n for n in names) + " where id = %s", tuple(row[n] for n in names) + (row_id,)))
    return row_id


def remove(table, row_id, user):
    """Deletes one row of table, when it is theirs to delete."""
    if table not in NOUN:
        raise Refused("This part may not save there.")
    if not _theirs(table, row_id, user):
        raise Refused("That " + NOUN[table] + " is not yours.")
    _saved(lambda: db.execute("delete from " + table + " where id = %s", (row_id,)))
