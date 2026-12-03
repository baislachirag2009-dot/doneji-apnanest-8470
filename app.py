"""ApnaNest: every page of the app, in plain Python.

Flask is the only non-syllabus piece: @app.route("/x") means "when someone
opens /x, run this function". Every page checks who is looking before it
shows anything, and every SQL statement takes its values as %s parameters.

The functions marked "# slot:" are the app's own rules (who may apply, what a
report counts). Everything else follows from the app's plan.
"""
import os
import re
import secrets
import time as clock
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from flask import Flask, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

import db
import doneji

# "Today" and "two hours before" are India's, wherever the host's clock is set.
os.environ["TZ"] = "Asia/Kolkata"
if hasattr(clock, "tzset"):
    clock.tzset()

app = Flask(__name__, template_folder="pages")
# No fallback on purpose: a default here would quietly become the real
# signing key the day someone forgets to set the variable.
app.secret_key = os.environ["SECRET_KEY"]

# DoneJi's supervision layer: the health ping, /privacy, /dashboard and the footer.
doneji.install(app)


@app.before_request
def no_nul_bytes():
    """A NUL byte is never real input, and the database refuses it: a plain answer, never a crash."""
    if any("\x00" in value for value in [*request.args.values(), *request.form.values()]):
        return "Something you typed has a hidden character that cannot be saved. Please go back and type it again.", 400


# The month fields each form sends, kept one way (a date on the 1st, text as "2031-03").
MONTH_FIELDS = {
    "new_gift_code": (("month", "date", "Month"),),
    "edit_gift_code": (("month", "date", "Month"),),
}
MONTH_NAMES = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


def month_of(text):
    """(year, month) from the ways people write a month ("2031-03", "March 2031", "15/03/2031"), or None."""
    t = " ".join(text.strip().lower().replace(",", " ").split())
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})(?:[-/.]\d{1,2})?(?:[ t].*)?", t)
    if m:
        year, month = int(m.group(1)), int(m.group(2))
    else:
        m = re.fullmatch(r"(?:\d{1,2}[-/.])?(\d{1,2})[-/.](\d{4})", t)
        if m:
            year, month = int(m.group(2)), int(m.group(1))
        else:
            m = re.fullmatch(r"([a-z]{3,9})\.? ?(\d{4})|(\d{4}) ?([a-z]{3,9})", t)
            word = (m.group(1) or m.group(4)) if m else ""
            if not m or word[:3] not in MONTH_NAMES:
                return None
            year, month = int(m.group(2) or m.group(3)), MONTH_NAMES.index(word[:3]) + 1
    return (year, month) if 1 <= month <= 12 and 1900 <= year <= 2200 else None


@app.before_request
def one_way_to_write_a_month():
    """A month is kept one way, so "once a month" and "this month" hold whatever was typed."""
    if request.method != "POST" or not request.path.startswith("/do/"):
        return None
    fields = MONTH_FIELDS.get(request.path.split("/")[2])
    if not fields:
        return None
    from werkzeug.datastructures import ImmutableMultiDict

    form = request.form.to_dict(flat=False)
    for name, kind, label in fields:
        typed = (form.get(name) or [""])[0]
        if typed.strip() == "":
            continue
        got = month_of(typed)
        if got is None and kind == "text":
            continue  # words that are no month are kept as typed: the form's month picker sends a month
        if got is None:
            flash("%s: pick a month, like March 2031." % label, "warning")
            return redirect(safe_back(request.form.get("back")))
        form[name] = ["%04d-%02d-01" % got if kind == "date" else "%04d-%02d" % got]
    request.form = ImmutableMultiDict([(key, value) for key, values in form.items() for value in values])
    return None


@app.route("/.well-known/doneji.txt")
def doneji_proof():
    """Proves this deployment is yours: DoneJi checks your site serves this token."""
    return os.environ.get("DONEJI_VERIFY_TOKEN", ""), 200, {"Content-Type": "text/plain"}


def current_user():
    """The logged-in person's row, or None."""
    user_id = session.get("user_id")
    if not user_id:
        return None
    return db.query_one("select id, name, email, role, approved, full_name from users where id = %s", (user_id,))


# Where each kind of account lands after logging in.
HOME_OF = {
    "family_member": "/family",
    "app_owner": "/owner/admin",
}


def home_of(user):
    return HOME_OF.get(user["role"], "/")


def safe_back(path):
    """A form's "come back here" address, only if it is a page of this site.

    No tab, newline or backslash: browsers drop or bend them, and "/	/x"
    becomes "//x", another site."""
    if not path or not path.startswith("/") or path.startswith("//") or chr(92) in path:
        return "/"
    if any(ord(c) < 32 or ord(c) == 127 for c in path):
        return "/"
    return path


def next_page(default):
    """Where a log in or sign up goes on: the page that sent the person here
    (?next=, such as the shop's checkout), only if it is a page of this site."""
    wanted = request.values.get("next") or ""
    return wanted if wanted and safe_back(wanted) == wanted else default


def app_owner_seat_open():
    """True until the first App owner account exists: only that first account may take the role."""
    return db.query_one("select id from users where role = 'app_owner' limit 1") is None


@app.context_processor
def page_context():
    """What every page knows: who is logged in and whether the App owner seat is still open."""
    return {"user": current_user(), "app_owner_seat_open": app_owner_seat_open()}


PAGE_SIZE = 50


def page_link(number):
    """The same list at page number, its filters kept."""
    from urllib.parse import urlencode

    args = request.args.to_dict()
    args["page"] = str(number)
    return request.path + "?" + urlencode(args)


def home_counts():
    """The live numbers on the front page: counts only, never anyone's rows."""
    return [
        db.query_one("select count(*) as n from memories")["n"],
        db.query_one("select count(*) as n from events")["n"],
        db.query_one("select count(*) as n from families")["n"],
        db.query_one("select count(*) as n from shopping_items")["n"],
        db.query_one("select count(*) as n from tasks")["n"],
        db.query_one("select count(*) as n from games")["n"],
        db.query_one("select count(*) as n from notifications")["n"],
        db.query_one("select count(*) as n from family_members")["n"],
        db.query_one("select count(*) as n from game_scores")["n"],
        db.query_one("select count(*) as n from memberships")["n"],
        db.query_one("select count(*) as n from code_redemptions")["n"],
        db.query_one("select count(*) as n from gift_codes")["n"],
    ]


def welcome_page_for_ghar_connect_with_sign(user=None, form=None):
    """The body of the "Welcome and Login" page.

    Returns {"stats": [{"label", "value"}], "columns": [names], "rows": [dictionaries]} for the page body.
    user: the logged-in account (id, name, role), or None. form: what was typed or picked (text).
    """
    # slot:welcome_page_for_ghar_connect_with_sign
    stats = []
    rows = []
    columns = ["name", "email", "role", "approved"]
    try:
        users = db.query("select name, email, role, approved from users order by created_at desc limit 10", ())
    except Exception:
        users = []
    rows = [{"name": u.get("name"), "email": u.get("email"), "role": u.get("role"), "approved": u.get("approved")} for u in users]
    try:
        families = db.query_one("select count(*) as n from families", ())
    except Exception:
        families = {"n": 0}
    try:
        members = db.query_one("select count(*) as n from users", ())
    except Exception:
        members = {"n": 0}
    try:
        events = db.query_one("select count(*) as n from events", ())
    except Exception:
        events = {"n": 0}
    stats = [
        {"label": "Families", "value": families["n"]},
        {"label": "Members", "value": members["n"]},
        {"label": "Shared events", "value": events["n"]},
        {"label": "Logged in as", "value": user["name"] if user else "Guest"},
    ]
    return {"stats": stats, "columns": columns, "rows": rows}
    # endslot:welcome_page_for_ghar_connect_with_sign

def my_family_event(event, user=None, form=None):
    """Yes when this event belongs to the viewer's family, else no.

    Returns (ok, reason): ok is True or False, reason is the sentence shown when it is False.
    event: a row of events (a dictionary), or None. user: the logged-in account (id, name, role), or None. form: what was typed or picked (text).
    """
    # slot:my_family_event
    if event is None:
        return (False, "This event no longer exists.")
    if user is None:
        return (False, "Please log in to view this event.")
    row = db.query_one(
        "select id from family_members where member = %s and family = %s",
        (user["id"], event["family"]),
    )
    if row is None:
        return (False, "This event belongs to another family.")
    return (True, "")
    # endslot:my_family_event

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        user = db.query_one("select id, role, approved, password_hash from users where email = %s", (email,))
        if user and check_password_hash(user["password_hash"], request.form.get("password", "")):
            if not user["approved"]:
                return render_template("login.html", error="Your account is waiting for approval.")
            session["user_id"] = user["id"]
            return redirect(next_page(home_of(user)))
        return render_template("login.html", error="Wrong email or password.")
    return render_template("login.html", error=None)


@app.route("/register", methods=["GET", "POST"])
def register():
    # The kind of account comes from the sign-up link (?role=...) or the form,
    # and is kept only if it is one of the ordinary roles anyone may pick.
    role = request.values.get("role", "family_member")
    if role not in ("family_member",):
        role = "family_member"
    # The App owner role goes to the FIRST account only, while the seat is open.
    role = "app_owner" if request.values.get("role") == "app_owner" and app_owner_seat_open() else role
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if not name or not email:
            return render_template("register.html", role=role, error="Name and email are required.")
        if len(password) < 8:
            return render_template("register.html", role=role, error="Password must be at least 8 characters.")
        if db.query_one("select id from users where email = %s", (email,)):
            return render_template("register.html", role=role, error="That email is already registered.")
        # The questions this kind of account is asked besides name, email and password.
        asked = {"family_member": ("full_name",), "app_owner": ("full_name",)}.get(role, ())
        if any("\x00" in value for value in request.form.values()):
            return render_template("register.html", role=role, error="Something you typed has a hidden character that cannot be saved. Please type it again.")
        for column, label in {"family_member": (("full_name", "Full name"),), "app_owner": (("full_name", "Full name"),)}.get(role, ()):
            if not request.form.get(column, "").strip():
                return render_template("register.html", role=role, error=label + " is required.")
        answers, problems = db.row_from_form(request.form, "users", only=asked) if asked else ({}, [])
        if problems:
            return render_template("register.html", role=role, error=problems[0])
        approved = role not in ("__none__",)
        new = db.insert_from_form("users", {"name": name, "email": email, "password_hash": generate_password_hash(password), "role": role, "approved": approved, **answers})
        if not approved:
            flash("Your account is made. It opens once it is approved.", "info")
            return redirect(url_for("login"))
        session["user_id"] = new["id"]
        return redirect(next_page(HOME_OF.get(role, "/")))
    return render_template("register.html", role=role, error=None)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("home"))


def dashboard_stats():
    """The App owner's dashboard: how much of everything there is."""
    user = current_user()
    if not user or user["role"] != "app_owner":
        return None
    stats = []
    stats.append({"label": "Families", "value": db.query_one("select count(*) as n from families")["n"], "foot": "in total"})
    stats.append({"label": "Family members", "value": db.query_one("select count(*) as n from family_members")["n"], "foot": "in total"})
    stats.append({"label": "Events", "value": db.query_one("select count(*) as n from events")["n"], "foot": "in total"})
    stats.append({"label": "Memories", "value": db.query_one("select count(*) as n from memories")["n"], "foot": "in total"})
    return {
        "eyebrow": "App owner",
        "title": "Dashboard",
        "actions": [
            {"label": "Owner Admin Dashboard", "href": "/owner/admin"},
            {"label": "Monthly Gift Code Management", "href": "/owner/gift-codes"},
        ],
        "stats": stats,
    }


@app.route("/")
def home():
    """Welcome and Login: the custom page, open to everyone."""
    user = current_user()
    body = welcome_page_for_ghar_connect_with_sign(user=user, form=request.values)
    return render_template("home.html", choices={}, body=body)

@app.route("/family/join")
def page_join_family():
    """Create or Join Family: the form page for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("That page is only for the family member.", "warning")
        return redirect(url_for("home"))
    row = None
    return render_template("join_family.html", choices={}, row=row)

@app.route("/family")
def page_family_dashboard():
    """Family Dashboard: the list page for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("That page is only for the family member.", "warning")
        return redirect(url_for("home"))
    # The options every dropdown on this page offers.
    choices = {
        "family": db.query("select t.id, t.name as label from families t order by label"),
    }
    page_no = max(1, min(request.args.get("page", 1, type=int) or 1, 100000))
    rows = db.query("select t.*, (select name from users where id = t.added_by) as added_by_label, t.title as dj_label, (select x.relation from family_members x where x.member = t.added_by order by x.id limit 1) as added_by__relation, (select x.birth_date from family_members x where x.member = t.added_by order by x.id limit 1) as added_by__birth_date, (select x.language from family_members x where x.member = t.added_by order by x.id limit 1) as added_by__language, (select x.private_profile from family_members x where x.member = t.added_by order by x.id limit 1) as added_by__private_profile, (select x.name from families x where x.id = t.family) as family_label from events t order by t.created_at desc limit %s offset %s", (PAGE_SIZE + 1, (page_no - 1) * PAGE_SIZE))
    next_url = page_link(page_no + 1) if len(rows) > PAGE_SIZE else None
    prev_url = page_link(page_no - 1) if page_no > 1 else None
    rows = rows[:PAGE_SIZE]
    # Only the rows my_family_event says yes to.
    rows = [row for row in rows if my_family_event(row, user=user, form=request.values)[0]]
    return render_template("family_dashboard.html", choices=choices, parent=None, next_url=next_url, prev_url=prev_url, rows=rows)

@app.route("/family/calendar")
def page_family_calendar():
    """Family Calendar: the list page for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("That page is only for the family member.", "warning")
        return redirect(url_for("home"))
    # The options every dropdown on this page offers.
    choices = {
        "family": db.query("select t.id, t.name as label from families t order by label"),
    }
    try:
        first = datetime.strptime((request.args.get("month") or "")[:7], "%Y-%m").date()
    except ValueError:
        first = date.today().replace(day=1)
    after = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    rows = db.query("select t.*, (select name from users where id = t.added_by) as added_by_label, t.title as dj_label, (select x.relation from family_members x where x.member = t.added_by order by x.id limit 1) as added_by__relation, (select x.birth_date from family_members x where x.member = t.added_by order by x.id limit 1) as added_by__birth_date, (select x.language from family_members x where x.member = t.added_by order by x.id limit 1) as added_by__language, (select x.private_profile from family_members x where x.member = t.added_by order by x.id limit 1) as added_by__private_profile, (select x.name from families x where x.id = t.family) as family_label from events t where t.date::date >= %s and t.date::date < %s order by t.date asc nulls last, t.created_at asc limit 500", (first, after))
    # Only the rows my_family_event says yes to.
    rows = [row for row in rows if my_family_event(row, user=user, form=request.values)[0]]
    import calendar as calendar_module

    weeks = calendar_module.Calendar().monthdatescalendar(first.year, first.month)
    by_day = {}
    for row in rows:
        day = row["date"]
        by_day.setdefault(day.date() if isinstance(day, datetime) else day, []).append(row)
    prev_month = (first - timedelta(days=1)).strftime("%Y-%m")
    return render_template("family_calendar.html", choices=choices, parent=None, weeks=weeks, by_day=by_day, first=first, prev_month=prev_month, next_month=after.strftime("%Y-%m"), rows=rows)

@app.route("/family/shopping")
def page_shopping_list():
    """Shopping List: the list page for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("That page is only for the family member.", "warning")
        return redirect(url_for("home"))
    # The options every dropdown on this page offers.
    choices = {
        "family": db.query("select t.id, t.name as label from families t order by label"),
    }
    page_no = max(1, min(request.args.get("page", 1, type=int) or 1, 100000))
    rows = db.query("select t.*, (select name from users where id = t.added_by) as added_by_label, t.name as dj_label, (select x.relation from family_members x where x.member = t.added_by order by x.id limit 1) as added_by__relation, (select x.birth_date from family_members x where x.member = t.added_by order by x.id limit 1) as added_by__birth_date, (select x.language from family_members x where x.member = t.added_by order by x.id limit 1) as added_by__language, (select x.private_profile from family_members x where x.member = t.added_by order by x.id limit 1) as added_by__private_profile, (select x.name from families x where x.id = t.family) as family_label from shopping_items t order by t.created_at desc limit %s offset %s", (PAGE_SIZE + 1, (page_no - 1) * PAGE_SIZE))
    next_url = page_link(page_no + 1) if len(rows) > PAGE_SIZE else None
    prev_url = page_link(page_no - 1) if page_no > 1 else None
    rows = rows[:PAGE_SIZE]
    return render_template("shopping_list.html", choices=choices, parent=None, next_url=next_url, prev_url=prev_url, rows=rows)

@app.route("/family/tasks")
def page_home_tasks():
    """Home Tasks: the list page for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("That page is only for the family member.", "warning")
        return redirect(url_for("home"))
    # The options every dropdown on this page offers.
    choices = {
        "family": db.query("select t.id, t.name as label from families t order by label"),
    }
    page_no = max(1, min(request.args.get("page", 1, type=int) or 1, 100000))
    rows = db.query("select t.*, (select name from users where id = t.assigned_to) as assigned_to_label, (select name from users where id = t.added_by) as added_by_label, t.title as dj_label, (select x.relation from family_members x where x.member = t.added_by order by x.id limit 1) as added_by__relation, (select x.birth_date from family_members x where x.member = t.added_by order by x.id limit 1) as added_by__birth_date, (select x.language from family_members x where x.member = t.added_by order by x.id limit 1) as added_by__language, (select x.private_profile from family_members x where x.member = t.added_by order by x.id limit 1) as added_by__private_profile, (select x.name from families x where x.id = t.family) as family_label from tasks t order by t.created_at desc limit %s offset %s", (PAGE_SIZE + 1, (page_no - 1) * PAGE_SIZE))
    next_url = page_link(page_no + 1) if len(rows) > PAGE_SIZE else None
    prev_url = page_link(page_no - 1) if page_no > 1 else None
    rows = rows[:PAGE_SIZE]
    return render_template("home_tasks.html", choices=choices, parent=None, next_url=next_url, prev_url=prev_url, rows=rows)

@app.route("/family/memories")
def page_memories_page():
    """Family Memories: the list page for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("That page is only for the family member.", "warning")
        return redirect(url_for("home"))
    # The options every dropdown on this page offers.
    choices = {
        "family": db.query("select t.id, t.name as label from families t order by label"),
    }
    page_no = max(1, min(request.args.get("page", 1, type=int) or 1, 100000))
    rows = db.query("select t.*, (select name from users where id = t.added_by) as added_by_label, t.title as dj_label, (select x.relation from family_members x where x.member = t.added_by order by x.id limit 1) as added_by__relation, (select x.birth_date from family_members x where x.member = t.added_by order by x.id limit 1) as added_by__birth_date, (select x.language from family_members x where x.member = t.added_by order by x.id limit 1) as added_by__language, (select x.private_profile from family_members x where x.member = t.added_by order by x.id limit 1) as added_by__private_profile, (select x.name from families x where x.id = t.family) as family_label from memories t order by t.created_at desc limit %s offset %s", (PAGE_SIZE + 1, (page_no - 1) * PAGE_SIZE))
    next_url = page_link(page_no + 1) if len(rows) > PAGE_SIZE else None
    prev_url = page_link(page_no - 1) if page_no > 1 else None
    rows = rows[:PAGE_SIZE]
    return render_template("memories_page.html", choices=choices, parent=None, next_url=next_url, prev_url=prev_url, rows=rows)

@app.route("/family/birthdays")
def page_birthday_reminders():
    """Birthday Reminders: the list page for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("That page is only for the family member.", "warning")
        return redirect(url_for("home"))
    # The options every dropdown on this page offers.
    choices = {
        "family": db.query("select t.id, t.name as label from families t order by label"),
    }
    page_no = max(1, min(request.args.get("page", 1, type=int) or 1, 100000))
    rows = db.query("select t.*, (select name from users where id = t.member) as member_label, concat_ws(', ', (select t1.name from families t1 where t1.id = t.family), to_char(t.birth_date, 'DD Mon')) as dj_label, (select x.name from families x where x.id = t.family) as family_label from family_members t order by t.birth_date asc nulls last, t.created_at asc limit %s offset %s", (PAGE_SIZE + 1, (page_no - 1) * PAGE_SIZE))
    next_url = page_link(page_no + 1) if len(rows) > PAGE_SIZE else None
    prev_url = page_link(page_no - 1) if page_no > 1 else None
    rows = rows[:PAGE_SIZE]
    return render_template("birthday_reminders.html", choices=choices, parent=None, next_url=next_url, prev_url=prev_url, rows=rows)

@app.route("/family/games")
def page_family_games():
    """Family Games: the list page for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("That page is only for the family member.", "warning")
        return redirect(url_for("home"))
    # The options every dropdown on this page offers.
    choices = {
        "game": db.query("select t.id, t.name as label from games t order by label"),
    }
    page_no = max(1, min(request.args.get("page", 1, type=int) or 1, 100000))
    rows = db.query("select t.*, t.name as dj_label from games t order by t.name asc nulls last, t.created_at asc limit %s offset %s", (PAGE_SIZE + 1, (page_no - 1) * PAGE_SIZE))
    next_url = page_link(page_no + 1) if len(rows) > PAGE_SIZE else None
    prev_url = page_link(page_no - 1) if page_no > 1 else None
    rows = rows[:PAGE_SIZE]
    return render_template("family_games.html", choices=choices, parent=None, next_url=next_url, prev_url=prev_url, rows=rows)

@app.route("/family/notifications")
def page_my_notifications():
    """Notifications: the list page for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("That page is only for the family member.", "warning")
        return redirect(url_for("home"))
    # The options every dropdown on this page offers.
    choices = {
        "family": db.query("select t.id, t.name as label from families t order by label"),
    }
    page_no = max(1, min(request.args.get("page", 1, type=int) or 1, 100000))
    rows = db.query("select t.*, (select name from users where id = t.member) as member_label, concat_ws(', ', (select t1.name from families t1 where t1.id = t.family), to_char(t.remind_on, 'DD Mon')) as dj_label, (select x.relation from family_members x where x.member = t.member order by x.id limit 1) as member__relation, (select x.birth_date from family_members x where x.member = t.member order by x.id limit 1) as member__birth_date, (select x.language from family_members x where x.member = t.member order by x.id limit 1) as member__language, (select x.private_profile from family_members x where x.member = t.member order by x.id limit 1) as member__private_profile, (select x.name from families x where x.id = t.family) as family_label from notifications t where t.member = %s order by t.remind_on desc nulls last, t.created_at desc limit %s offset %s", (user["id"], PAGE_SIZE + 1, (page_no - 1) * PAGE_SIZE))
    next_url = page_link(page_no + 1) if len(rows) > PAGE_SIZE else None
    prev_url = page_link(page_no - 1) if page_no > 1 else None
    rows = rows[:PAGE_SIZE]
    return render_template("my_notifications.html", choices=choices, parent=None, next_url=next_url, prev_url=prev_url, rows=rows)

@app.route("/family/membership")
def page_membership_page():
    """Membership Plans: the list page for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("That page is only for the family member.", "warning")
        return redirect(url_for("home"))
    # The options every dropdown on this page offers.
    choices = {
        "family": db.query("select t.id, t.name as label from families t order by label"),
    }
    page_no = max(1, min(request.args.get("page", 1, type=int) or 1, 100000))
    rows = db.query("select t.*, (select name from users where id = t.member) as member_label, concat_ws(', ', (select t1.name from families t1 where t1.id = t.family), to_char(t.requested_on, 'DD Mon')) as dj_label, (select x.relation from family_members x where x.member = t.member order by x.id limit 1) as member__relation, (select x.birth_date from family_members x where x.member = t.member order by x.id limit 1) as member__birth_date, (select x.language from family_members x where x.member = t.member order by x.id limit 1) as member__language, (select x.private_profile from family_members x where x.member = t.member order by x.id limit 1) as member__private_profile, (select x.name from families x where x.id = t.family) as family_label from memberships t where t.member = %s order by t.created_at desc limit %s offset %s", (user["id"], PAGE_SIZE + 1, (page_no - 1) * PAGE_SIZE))
    next_url = page_link(page_no + 1) if len(rows) > PAGE_SIZE else None
    prev_url = page_link(page_no - 1) if page_no > 1 else None
    rows = rows[:PAGE_SIZE]
    return render_template("membership_page.html", choices=choices, parent=None, next_url=next_url, prev_url=prev_url, rows=rows)

@app.route("/family/redeem")
def page_redeem_code():
    """Redeem Gift Code: the form page for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("That page is only for the family member.", "warning")
        return redirect(url_for("home"))
    # The options every dropdown on this page offers.
    choices = {
        "gift_code": db.query("select t.id, t.code as label from gift_codes t order by label"),
    }
    # The form edits the person's own code_redemption, or starts it when there is none yet.
    row = db.query_one("select * from code_redemptions where member = %s", (user["id"],))
    return render_template("redeem_code.html", choices=choices, row=row)

@app.route("/family/membership/history")
def page_membership_history():
    """Membership History: the list page for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("That page is only for the family member.", "warning")
        return redirect(url_for("home"))
    page_no = max(1, min(request.args.get("page", 1, type=int) or 1, 100000))
    rows = db.query("select t.*, (select name from users where id = t.member) as member_label, concat_ws(', ', (select t1.name from families t1 where t1.id = t.family), to_char(t.requested_on, 'DD Mon')) as dj_label, (select x.relation from family_members x where x.member = t.member order by x.id limit 1) as member__relation, (select x.birth_date from family_members x where x.member = t.member order by x.id limit 1) as member__birth_date, (select x.language from family_members x where x.member = t.member order by x.id limit 1) as member__language, (select x.private_profile from family_members x where x.member = t.member order by x.id limit 1) as member__private_profile, (select x.name from families x where x.id = t.family) as family_label from memberships t where t.member = %s order by t.requested_on desc nulls last, t.created_at desc limit %s offset %s", (user["id"], PAGE_SIZE + 1, (page_no - 1) * PAGE_SIZE))
    next_url = page_link(page_no + 1) if len(rows) > PAGE_SIZE else None
    prev_url = page_link(page_no - 1) if page_no > 1 else None
    rows = rows[:PAGE_SIZE]
    return render_template("membership_history.html", choices={}, parent=None, next_url=next_url, prev_url=prev_url, rows=rows)

@app.route("/family/settings")
def page_settings():
    """Settings and Privacy: the list page for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("That page is only for the family member.", "warning")
        return redirect(url_for("home"))
    page_no = max(1, min(request.args.get("page", 1, type=int) or 1, 100000))
    rows = db.query("select t.*, (select name from users where id = t.member) as member_label, concat_ws(', ', (select t1.name from families t1 where t1.id = t.family), to_char(t.birth_date, 'DD Mon')) as dj_label, (select x.name from families x where x.id = t.family) as family_label from family_members t where t.member = %s order by t.created_at desc limit %s offset %s", (user["id"], PAGE_SIZE + 1, (page_no - 1) * PAGE_SIZE))
    next_url = page_link(page_no + 1) if len(rows) > PAGE_SIZE else None
    prev_url = page_link(page_no - 1) if page_no > 1 else None
    rows = rows[:PAGE_SIZE]
    return render_template("settings.html", choices={}, parent=None, next_url=next_url, prev_url=prev_url, rows=rows)

@app.route("/owner/admin")
def page_owner_admin():
    """Owner Admin Dashboard: the dashboard page for app_owner."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("app_owner",):
        flash("That page is only for the app owner.", "warning")
        return redirect(url_for("home"))
    # The memberships this page lists.
    rows = db.query("select t.*, (select name from users where id = t.member) as member_label, concat_ws(', ', (select t1.name from families t1 where t1.id = t.family), to_char(t.requested_on, 'DD Mon')) as dj_label, (select x.relation from family_members x where x.member = t.member order by x.id limit 1) as member__relation, (select x.birth_date from family_members x where x.member = t.member order by x.id limit 1) as member__birth_date, (select x.language from family_members x where x.member = t.member order by x.id limit 1) as member__language, (select x.private_profile from family_members x where x.member = t.member order by x.id limit 1) as member__private_profile, (select x.name from families x where x.id = t.family) as family_label from memberships t order by t.created_at desc limit 200")
    stats = []
    stats.append({"label": "Memberships", "value": db.query_one("select count(*) as n from memberships")["n"]})
    stats.append({"label": "Families", "value": db.query_one("select count(*) as n from families")["n"]})
    stats.append({"label": "Family members", "value": db.query_one("select count(*) as n from family_members")["n"]})
    stats.append({"label": "Events", "value": db.query_one("select count(*) as n from events")["n"]})
    stats.append({"label": "Memories", "value": db.query_one("select count(*) as n from memories")["n"]})
    stats.append({"label": "Shopping list", "value": db.query_one("select count(*) as n from shopping_items")["n"]})
    return render_template("owner_admin.html", choices={}, rows=rows, stats=stats)

@app.route("/owner/gift-codes")
def page_gift_code_management():
    """Monthly Gift Code Management: the list page for app_owner."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("app_owner",):
        flash("That page is only for the app owner.", "warning")
        return redirect(url_for("home"))
    page_no = max(1, min(request.args.get("page", 1, type=int) or 1, 100000))
    rows = db.query("select t.*, t.code as dj_label from gift_codes t order by t.created_at desc limit %s offset %s", (PAGE_SIZE + 1, (page_no - 1) * PAGE_SIZE))
    next_url = page_link(page_no + 1) if len(rows) > PAGE_SIZE else None
    prev_url = page_link(page_no - 1) if page_no > 1 else None
    rows = rows[:PAGE_SIZE]
    return render_template("gift_code_management.html", choices={}, parent=None, next_url=next_url, prev_url=prev_url, rows=rows)

@app.route("/do/create_family", methods=["POST"])
@app.route("/do/create_family/<int:row_id>", methods=["POST"])
def act_create_family(row_id=None):
    """Create family: create family, for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("Only the family member can do that.", "warning")
        return redirect(url_for("home"))
    back = safe_back(request.form.get("back"))
    if any("\x00" in value for value in request.form.values()):
        flash("Something you typed has a hidden character that cannot be saved. Please type it again.", "warning")
        return redirect(back)
    row, errors = db.row_from_form(request.form, "families", required=("name",), only=("name",))
    if errors:
        flash(errors[0], "warning")
        return redirect(back)
    if row.get("name") is not None and len(str(row.get("name"))) > 200:
        flash("Family name is too long (200 letters at most).", "warning")
        return redirect(back)
    row["code"] = secrets.token_hex(3).upper()
    if row.get("code") is not None and db.query_one("select id from families where code = %s", (row["code"],)):
        flash("That join code is already taken.", "warning")
        return redirect(back)
    try:
        new = db.insert_from_form("families", row)
    except Exception as exc:
        if "unique" not in str(exc).lower() and "duplicate" not in str(exc).lower():
            raise
        flash("That family already exists.", "warning")
        return redirect(back)
    flash("Create family: done.", "success")
    return redirect(back)

@app.route("/do/join_family", methods=["POST"])
@app.route("/do/join_family/<int:row_id>", methods=["POST"])
def act_join_family(row_id=None):
    """Join family: update family member row, for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("Only the family member can do that.", "warning")
        return redirect(url_for("home"))
    back = safe_back(request.form.get("back"))
    if any("\x00" in value for value in request.form.values()):
        flash("Something you typed has a hidden character that cannot be saved. Please type it again.", "warning")
        return redirect(back)
    own = db.query_one("select id from family_members where member = %s", (user["id"],))
    row_id = own["id"] if own else None
    row = db.query_one("select * from family_members where id = %s", (row_id,)) if row_id and row_id <= 2147483647 else None
    if row is None:
        new, errors = db.row_from_form(request.form, "family_members", required=("relation",), only=("family", "relation", "birth_date"))
        if errors:
            flash(errors[0], "warning")
            return redirect(back)
        if new.get("family") is not None and not 0 < new.get("family") <= 2147483647:
            flash("Please pick a family from the list.", "warning")
            return redirect(back)
        if new.get("relation") is not None and new.get("relation") not in ("child", "adult", "parent", "senior_citizen"):
            flash("Please pick a relation from the list.", "warning")
            return redirect(back)
        new["member"] = user["id"]
        row = new
        if db.query_one("select id from family_members where member = %s and family = %s", (row.get("member"), row.get("family"),)):
            flash("That family member already exists.", "warning")
            return redirect(back)
        db.insert_from_form("family_members", new)
        flash("Join family: done.", "success")
        if session.get("next_after"):
            return redirect(safe_back(session.pop("next_after")))
        return redirect(back)
    if row["member"] != user["id"]:
        flash("That family member is not yours.", "warning")
        return redirect(back)
    parent = db.query_one("select * from families where id = %s", (row["family"],))
    # A family member acts only on their own family member row.
    if user["role"] == "family_member" and not db.query_one("select 1 from family_members t where t.id = %s and t.member = %s", (row["id"], user["id"])):
        flash("That family member is not yours.", "warning")
        return redirect(back)
    changes, errors = db.row_from_form(request.form, "family_members", required=("relation",), only=("family", "relation", "birth_date"))
    if errors:
        flash(errors[0], "warning")
        return redirect(back)
    if changes.get("family") is not None and not 0 < changes.get("family") <= 2147483647:
        flash("Please pick a family from the list.", "warning")
        return redirect(back)
    if changes.get("relation") is not None and changes.get("relation") not in ("child", "adult", "parent", "senior_citizen"):
        flash("Please pick a relation from the list.", "warning")
        return redirect(back)
    if db.query_one("select id from family_members where member = %s and family = %s and id <> %s", ({**row, **changes}.get("member"), {**row, **changes}.get("family"), row["id"],)):
        flash("That family member already exists.", "warning")
        return redirect(back)
    db.execute("update family_members set family = %s, relation = %s, birth_date = %s where id = %s", (changes.get("family"), changes.get("relation"), changes.get("birth_date"), row["id"]))
    flash("Join family: done.", "success")
    if session.get("next_after"):
        return redirect(safe_back(session.pop("next_after")))
    return redirect(back)

@app.route("/do/add_event", methods=["POST"])
@app.route("/do/add_event/<int:row_id>", methods=["POST"])
def act_add_event(row_id=None):
    """Add event: create event, for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("Only the family member can do that.", "warning")
        return redirect(url_for("home"))
    back = safe_back(request.form.get("back"))
    if any("\x00" in value for value in request.form.values()):
        flash("Something you typed has a hidden character that cannot be saved. Please type it again.", "warning")
        return redirect(back)
    row, errors = db.row_from_form(request.form, "events", required=("title", "date"), only=("title", "date", "notes", "family"))
    if errors:
        flash(errors[0], "warning")
        return redirect(back)
    if row.get("title") is not None and len(str(row.get("title"))) > 200:
        flash("Title is too long (200 letters at most).", "warning")
        return redirect(back)
    if row.get("notes") is not None and len(str(row.get("notes"))) > 200:
        flash("Notes is too long (200 letters at most).", "warning")
        return redirect(back)
    if row.get("family") is None:
        flash("Family is required.", "warning")
        return redirect(back)
    parent = db.query_one("select * from families where id = %s", (row["family"],)) if 0 < row["family"] <= 2147483647 else None
    if parent is None:
        flash("That family no longer exists.", "warning")
        return redirect(back)
    row["family"] = parent["id"]
    row["added_by"] = user["id"]
    passed = db.query_one("select (t.date >= current_date) as ok from (select %s::date as date, now()::timestamp as created_at, null::integer as id) t", (row.get("date"),))
    if passed and passed["ok"] is False:
        flash("Please pick a date from today on.", "warning")
        return redirect(back)
    try:
        new = db.insert_from_form("events", row)
    except Exception as exc:
        if "unique" not in str(exc).lower() and "duplicate" not in str(exc).lower():
            raise
        flash("That event already exists.", "warning")
        return redirect(back)
    flash("Add event: done.", "success")
    return redirect(back)

@app.route("/do/add_memory", methods=["POST"])
@app.route("/do/add_memory/<int:row_id>", methods=["POST"])
def act_add_memory(row_id=None):
    """Add memory: create memory, for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("Only the family member can do that.", "warning")
        return redirect(url_for("home"))
    back = safe_back(request.form.get("back"))
    if any("\x00" in value for value in request.form.values()):
        flash("Something you typed has a hidden character that cannot be saved. Please type it again.", "warning")
        return redirect(back)
    row, errors = db.row_from_form(request.form, "memories", required=("title",), only=("title", "story", "photo", "family"))
    if errors:
        flash(errors[0], "warning")
        return redirect(back)
    if row.get("title") is not None and len(str(row.get("title"))) > 200:
        flash("Title is too long (200 letters at most).", "warning")
        return redirect(back)
    if row.get("story") is not None and len(str(row.get("story"))) > 4000:
        flash("Story is too long (4000 letters at most).", "warning")
        return redirect(back)
    if row.get("photo") is not None and row.get("photo") != "" and not (row.get("photo").startswith(("data:image/jpeg;base64,", "data:image/png;base64,", "data:image/webp;base64,")) and len(row.get("photo")) <= 600000):
        flash("That photo could not be saved. Please pick a photo (JPG or PNG).", "warning")
        return redirect(back)
    if row.get("family") is None:
        flash("Family is required.", "warning")
        return redirect(back)
    parent = db.query_one("select * from families where id = %s", (row["family"],)) if 0 < row["family"] <= 2147483647 else None
    if parent is None:
        flash("That family no longer exists.", "warning")
        return redirect(back)
    row["family"] = parent["id"]
    row["added_by"] = user["id"]
    try:
        new = db.insert_from_form("memories", row)
    except Exception as exc:
        if "unique" not in str(exc).lower() and "duplicate" not in str(exc).lower():
            raise
        flash("That memory already exists.", "warning")
        return redirect(back)
    flash("Add memory: done.", "success")
    return redirect(back)

@app.route("/do/add_item", methods=["POST"])
@app.route("/do/add_item/<int:row_id>", methods=["POST"])
def act_add_item(row_id=None):
    """Add item: create shopping item, for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("Only the family member can do that.", "warning")
        return redirect(url_for("home"))
    back = safe_back(request.form.get("back"))
    if any("\x00" in value for value in request.form.values()):
        flash("Something you typed has a hidden character that cannot be saved. Please type it again.", "warning")
        return redirect(back)
    row, errors = db.row_from_form(request.form, "shopping_items", required=("name",), only=("name", "quantity", "family"))
    if errors:
        flash(errors[0], "warning")
        return redirect(back)
    if row.get("name") is not None and len(str(row.get("name"))) > 200:
        flash("Item is too long (200 letters at most).", "warning")
        return redirect(back)
    if row.get("quantity") is not None and row.get("quantity") < 1:
        flash("Quantity must be at least 1.", "warning")
        return redirect(back)
    if row.get("quantity") is not None and abs(row.get("quantity")) > 2147483647:
        flash("The number for quantity is too big.", "warning")
        return redirect(back)
    if row.get("family") is None:
        flash("Family is required.", "warning")
        return redirect(back)
    parent = db.query_one("select * from families where id = %s", (row["family"],)) if 0 < row["family"] <= 2147483647 else None
    if parent is None:
        flash("That family no longer exists.", "warning")
        return redirect(back)
    row["family"] = parent["id"]
    row["added_by"] = user["id"]
    try:
        new = db.insert_from_form("shopping_items", row)
    except Exception as exc:
        if "unique" not in str(exc).lower() and "duplicate" not in str(exc).lower():
            raise
        flash("That shopping list already exists.", "warning")
        return redirect(back)
    flash("Add item: done.", "success")
    return redirect(back)

@app.route("/do/add_task", methods=["POST"])
@app.route("/do/add_task/<int:row_id>", methods=["POST"])
def act_add_task(row_id=None):
    """Add task: create task, for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("Only the family member can do that.", "warning")
        return redirect(url_for("home"))
    back = safe_back(request.form.get("back"))
    if any("\x00" in value for value in request.form.values()):
        flash("Something you typed has a hidden character that cannot be saved. Please type it again.", "warning")
        return redirect(back)
    row, errors = db.row_from_form(request.form, "tasks", required=("title",), only=("title", "due_on", "family"))
    if errors:
        flash(errors[0], "warning")
        return redirect(back)
    if row.get("title") is not None and len(str(row.get("title"))) > 200:
        flash("Task is too long (200 letters at most).", "warning")
        return redirect(back)
    if row.get("family") is None:
        flash("Family is required.", "warning")
        return redirect(back)
    parent = db.query_one("select * from families where id = %s", (row["family"],)) if 0 < row["family"] <= 2147483647 else None
    if parent is None:
        flash("That family no longer exists.", "warning")
        return redirect(back)
    row["family"] = parent["id"]
    row["added_by"] = user["id"]
    row["assigned_to"] = user["id"]
    try:
        new = db.insert_from_form("tasks", row)
    except Exception as exc:
        if "unique" not in str(exc).lower() and "duplicate" not in str(exc).lower():
            raise
        flash("That home task already exists.", "warning")
        return redirect(back)
    flash("Add task: done.", "success")
    return redirect(back)

@app.route("/do/add_reminder", methods=["POST"])
@app.route("/do/add_reminder/<int:row_id>", methods=["POST"])
def act_add_reminder(row_id=None):
    """Add reminder: create notification, for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("Only the family member can do that.", "warning")
        return redirect(url_for("home"))
    back = safe_back(request.form.get("back"))
    if any("\x00" in value for value in request.form.values()):
        flash("Something you typed has a hidden character that cannot be saved. Please type it again.", "warning")
        return redirect(back)
    row, errors = db.row_from_form(request.form, "notifications", required=("message",), only=("message", "kind", "remind_on", "family"))
    if errors:
        flash(errors[0], "warning")
        return redirect(back)
    if row.get("message") is not None and len(str(row.get("message"))) > 200:
        flash("Message is too long (200 letters at most).", "warning")
        return redirect(back)
    if row.get("kind") is not None and row.get("kind") not in ("reminder", "notice"):
        flash("Please pick a kind from the list.", "warning")
        return redirect(back)
    if row.get("family") is None:
        flash("Family is required.", "warning")
        return redirect(back)
    parent = db.query_one("select * from families where id = %s", (row["family"],)) if 0 < row["family"] <= 2147483647 else None
    if parent is None:
        flash("That family no longer exists.", "warning")
        return redirect(back)
    row["family"] = parent["id"]
    row["member"] = user["id"]
    try:
        new = db.insert_from_form("notifications", row)
    except Exception as exc:
        if "unique" not in str(exc).lower() and "duplicate" not in str(exc).lower():
            raise
        flash("That notification already exists.", "warning")
        return redirect(back)
    flash("Add reminder: done.", "success")
    return redirect(back)

@app.route("/do/request_membership", methods=["POST"])
@app.route("/do/request_membership/<int:row_id>", methods=["POST"])
def act_request_membership(row_id=None):
    """Request membership: create membership, for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("Only the family member can do that.", "warning")
        return redirect(url_for("home"))
    back = safe_back(request.form.get("back"))
    if any("\x00" in value for value in request.form.values()):
        flash("Something you typed has a hidden character that cannot be saved. Please type it again.", "warning")
        return redirect(back)
    row, errors = db.row_from_form(request.form, "memberships", required=("plan",), only=("plan", "family"))
    if errors:
        flash(errors[0], "warning")
        return redirect(back)
    if row.get("plan") is not None and row.get("plan") not in ("monthly", "yearly", "lifetime", "premium"):
        flash("Please pick a plan from the list.", "warning")
        return redirect(back)
    if row.get("family") is None:
        flash("Family is required.", "warning")
        return redirect(back)
    parent = db.query_one("select * from families where id = %s", (row["family"],)) if 0 < row["family"] <= 2147483647 else None
    if parent is None:
        flash("That family no longer exists.", "warning")
        return redirect(back)
    row["family"] = parent["id"]
    row["member"] = user["id"]
    row["requested_on"] = date.today()
    try:
        new = db.insert_from_form("memberships", row)
    except Exception as exc:
        if "unique" not in str(exc).lower() and "duplicate" not in str(exc).lower():
            raise
        flash("That membership already exists.", "warning")
        return redirect(back)
    # Dates this action writes: requested_on.
    db.execute("update memberships set requested_on = %s where id = %s", (date.today(), new["id"]))
    flash("Request membership: done.", "success")
    return redirect(back)

@app.route("/do/update_language", methods=["POST"])
@app.route("/do/update_language/<int:row_id>", methods=["POST"])
def act_update_language(row_id=None):
    """Update language: update family member row, for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("Only the family member can do that.", "warning")
        return redirect(url_for("home"))
    back = safe_back(request.form.get("back"))
    if any("\x00" in value for value in request.form.values()):
        flash("Something you typed has a hidden character that cannot be saved. Please type it again.", "warning")
        return redirect(back)
    own = db.query_one("select id from family_members where member = %s", (user["id"],))
    row_id = own["id"] if own else None
    row = db.query_one("select * from family_members where id = %s", (row_id,)) if row_id and row_id <= 2147483647 else None
    if row is None:
        new, errors = db.row_from_form(request.form, "family_members", required=("relation",), only=("language", "relation"))
        if errors:
            flash(errors[0], "warning")
            return redirect(back)
        if new.get("language") is not None and new.get("language") not in ("English", "Hindi"):
            flash("Please pick a language from the list.", "warning")
            return redirect(back)
        if new.get("relation") is not None and new.get("relation") not in ("child", "adult", "parent", "senior_citizen"):
            flash("Please pick a relation from the list.", "warning")
            return redirect(back)
        new["member"] = user["id"]
        row = new
        if db.query_one("select id from family_members where member = %s and family = %s", (row.get("member"), row.get("family"),)):
            flash("That family member already exists.", "warning")
            return redirect(back)
        db.insert_from_form("family_members", new)
        flash("Update language: done.", "success")
        if session.get("next_after"):
            return redirect(safe_back(session.pop("next_after")))
        return redirect(back)
    if row["member"] != user["id"]:
        flash("That family member is not yours.", "warning")
        return redirect(back)
    parent = db.query_one("select * from families where id = %s", (row["family"],))
    # A family member acts only on their own family member row.
    if user["role"] == "family_member" and not db.query_one("select 1 from family_members t where t.id = %s and t.member = %s", (row["id"], user["id"])):
        flash("That family member is not yours.", "warning")
        return redirect(back)
    changes, errors = db.row_from_form(request.form, "family_members", required=("relation",), only=("language", "relation"))
    if errors:
        flash(errors[0], "warning")
        return redirect(back)
    if changes.get("language") is not None and changes.get("language") not in ("English", "Hindi"):
        flash("Please pick a language from the list.", "warning")
        return redirect(back)
    if changes.get("relation") is not None and changes.get("relation") not in ("child", "adult", "parent", "senior_citizen"):
        flash("Please pick a relation from the list.", "warning")
        return redirect(back)
    if db.query_one("select id from family_members where member = %s and family = %s and id <> %s", ({**row, **changes}.get("member"), {**row, **changes}.get("family"), row["id"],)):
        flash("That family member already exists.", "warning")
        return redirect(back)
    db.execute("update family_members set language = %s, relation = %s where id = %s", (changes.get("language"), changes.get("relation"), row["id"]))
    flash("Update language: done.", "success")
    if session.get("next_after"):
        return redirect(safe_back(session.pop("next_after")))
    return redirect(back)

@app.route("/do/update_privacy", methods=["POST"])
@app.route("/do/update_privacy/<int:row_id>", methods=["POST"])
def act_update_privacy(row_id=None):
    """Update privacy: update family member row, for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("Only the family member can do that.", "warning")
        return redirect(url_for("home"))
    back = safe_back(request.form.get("back"))
    if any("\x00" in value for value in request.form.values()):
        flash("Something you typed has a hidden character that cannot be saved. Please type it again.", "warning")
        return redirect(back)
    own = db.query_one("select id from family_members where member = %s", (user["id"],))
    row_id = own["id"] if own else None
    row = db.query_one("select * from family_members where id = %s", (row_id,)) if row_id and row_id <= 2147483647 else None
    if row is None:
        new, errors = db.row_from_form(request.form, "family_members", required=("relation",), only=("private_profile", "relation"))
        if errors:
            flash(errors[0], "warning")
            return redirect(back)
        if new.get("relation") is not None and new.get("relation") not in ("child", "adult", "parent", "senior_citizen"):
            flash("Please pick a relation from the list.", "warning")
            return redirect(back)
        new["member"] = user["id"]
        row = new
        if db.query_one("select id from family_members where member = %s and family = %s", (row.get("member"), row.get("family"),)):
            flash("That family member already exists.", "warning")
            return redirect(back)
        db.insert_from_form("family_members", new)
        flash("Update privacy: done.", "success")
        if session.get("next_after"):
            return redirect(safe_back(session.pop("next_after")))
        return redirect(back)
    if row["member"] != user["id"]:
        flash("That family member is not yours.", "warning")
        return redirect(back)
    parent = db.query_one("select * from families where id = %s", (row["family"],))
    # A family member acts only on their own family member row.
    if user["role"] == "family_member" and not db.query_one("select 1 from family_members t where t.id = %s and t.member = %s", (row["id"], user["id"])):
        flash("That family member is not yours.", "warning")
        return redirect(back)
    changes, errors = db.row_from_form(request.form, "family_members", required=("relation",), only=("private_profile", "relation"))
    if errors:
        flash(errors[0], "warning")
        return redirect(back)
    if changes.get("relation") is not None and changes.get("relation") not in ("child", "adult", "parent", "senior_citizen"):
        flash("Please pick a relation from the list.", "warning")
        return redirect(back)
    if db.query_one("select id from family_members where member = %s and family = %s and id <> %s", ({**row, **changes}.get("member"), {**row, **changes}.get("family"), row["id"],)):
        flash("That family member already exists.", "warning")
        return redirect(back)
    db.execute("update family_members set private_profile = %s, relation = %s where id = %s", (bool(changes.get("private_profile")), changes.get("relation"), row["id"]))
    flash("Update privacy: done.", "success")
    if session.get("next_after"):
        return redirect(safe_back(session.pop("next_after")))
    return redirect(back)

@app.route("/do/redeem_gift_code", methods=["POST"])
@app.route("/do/redeem_gift_code/<int:row_id>", methods=["POST"])
def act_redeem_gift_code(row_id=None):
    """Redeem gift code: create code redemption, for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("Only the family member can do that.", "warning")
        return redirect(url_for("home"))
    back = safe_back(request.form.get("back"))
    if any("\x00" in value for value in request.form.values()):
        flash("Something you typed has a hidden character that cannot be saved. Please type it again.", "warning")
        return redirect(back)
    row, errors = db.row_from_form(request.form, "code_redemptions", required=(), only=("gift_code",))
    if errors:
        flash(errors[0], "warning")
        return redirect(back)
    if row.get("gift_code") is None:
        flash("Monthly gift code is required.", "warning")
        return redirect(back)
    parent = db.query_one("select * from gift_codes where id = %s", (row["gift_code"],)) if 0 < row["gift_code"] <= 2147483647 else None
    if parent is None:
        flash("That monthly gift code no longer exists.", "warning")
        return redirect(back)
    row["gift_code"] = parent["id"]
    row["member"] = user["id"]
    if db.query_one("select id from code_redemptions where member = %s and gift_code = %s", (row.get("member"), row.get("gift_code"),)):
        flash("That code redemption already exists.", "warning")
        return redirect(back)
    row["redeemed_on"] = date.today()
    try:
        new = db.insert_from_form("code_redemptions", row)
    except Exception as exc:
        if "unique" not in str(exc).lower() and "duplicate" not in str(exc).lower():
            raise
        flash("That code redemption already exists.", "warning")
        return redirect(back)
    # Dates this action writes: redeemed_on.
    db.execute("update code_redemptions set redeemed_on = %s where id = %s", (date.today(), new["id"]))
    flash("Redeem gift code: done.", "success")
    return redirect(back)

@app.route("/do/add_game", methods=["POST"])
@app.route("/do/add_game/<int:row_id>", methods=["POST"])
def act_add_game(row_id=None):
    """Add game: create game, for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("Only the family member can do that.", "warning")
        return redirect(url_for("home"))
    back = safe_back(request.form.get("back"))
    if any("\x00" in value for value in request.form.values()):
        flash("Something you typed has a hidden character that cannot be saved. Please type it again.", "warning")
        return redirect(back)
    row, errors = db.row_from_form(request.form, "games", required=("name",), only=("name", "description"))
    if errors:
        flash(errors[0], "warning")
        return redirect(back)
    if row.get("name") is not None and len(str(row.get("name"))) > 200:
        flash("Game is too long (200 letters at most).", "warning")
        return redirect(back)
    if row.get("description") is not None and len(str(row.get("description"))) > 200:
        flash("How to play is too long (200 letters at most).", "warning")
        return redirect(back)
    try:
        new = db.insert_from_form("games", row)
    except Exception as exc:
        if "unique" not in str(exc).lower() and "duplicate" not in str(exc).lower():
            raise
        flash("That family game already exists.", "warning")
        return redirect(back)
    flash("Add game: done.", "success")
    return redirect(back)

@app.route("/do/save_score", methods=["POST"])
@app.route("/do/save_score/<int:row_id>", methods=["POST"])
def act_save_score(row_id=None):
    """Save score: create game score, for family_member."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("family_member",):
        flash("Only the family member can do that.", "warning")
        return redirect(url_for("home"))
    back = safe_back(request.form.get("back"))
    if any("\x00" in value for value in request.form.values()):
        flash("Something you typed has a hidden character that cannot be saved. Please type it again.", "warning")
        return redirect(back)
    row, errors = db.row_from_form(request.form, "game_scores", required=(), only=("game", "score"))
    if errors:
        flash(errors[0], "warning")
        return redirect(back)
    if row.get("score") is not None and not 0 <= row.get("score") <= 1000:
        flash("Score must be from 0 to 1000.", "warning")
        return redirect(back)
    if row.get("game") is None:
        flash("Family game is required.", "warning")
        return redirect(back)
    parent = db.query_one("select * from games where id = %s", (row["game"],)) if 0 < row["game"] <= 2147483647 else None
    if parent is None:
        flash("That family game no longer exists.", "warning")
        return redirect(back)
    row["game"] = parent["id"]
    row["player"] = user["id"]
    if db.query_one("select id from game_scores where player = %s and game = %s", (row.get("player"), row.get("game"),)):
        flash("That game score already exists.", "warning")
        return redirect(back)
    try:
        new = db.insert_from_form("game_scores", row)
    except Exception as exc:
        if "unique" not in str(exc).lower() and "duplicate" not in str(exc).lower():
            raise
        flash("That game score already exists.", "warning")
        return redirect(back)
    flash("Save score: done.", "success")
    return redirect(back)

@app.route("/do/new_gift_code", methods=["POST"])
@app.route("/do/new_gift_code/<int:row_id>", methods=["POST"])
def act_new_gift_code(row_id=None):
    """New gift code: create gift code, for app_owner."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("app_owner",):
        flash("Only the app owner can do that.", "warning")
        return redirect(url_for("home"))
    back = safe_back(request.form.get("back"))
    if any("\x00" in value for value in request.form.values()):
        flash("Something you typed has a hidden character that cannot be saved. Please type it again.", "warning")
        return redirect(back)
    row, errors = db.row_from_form(request.form, "gift_codes", required=("month",), only=("code", "month"))
    if errors:
        flash(errors[0], "warning")
        return redirect(back)
    row["code"] = secrets.token_hex(3).upper()
    if row.get("code") is not None and db.query_one("select id from gift_codes where code = %s", (row["code"],)):
        flash("That code is already taken.", "warning")
        return redirect(back)
    if row.get("month") is not None and db.query_one("select id from gift_codes where month = %s", (row["month"],)):
        flash("That month is already taken.", "warning")
        return redirect(back)
    try:
        new = db.insert_from_form("gift_codes", row)
    except Exception as exc:
        if "unique" not in str(exc).lower() and "duplicate" not in str(exc).lower():
            raise
        flash("That monthly gift code already exists.", "warning")
        return redirect(back)
    flash("New gift code: done.", "success")
    return redirect(back)

@app.route("/do/edit_gift_code", methods=["POST"])
@app.route("/do/edit_gift_code/<int:row_id>", methods=["POST"])
def act_edit_gift_code(row_id=None):
    """Edit gift code: update gift code, for app_owner."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("app_owner",):
        flash("Only the app owner can do that.", "warning")
        return redirect(url_for("home"))
    back = safe_back(request.form.get("back"))
    if any("\x00" in value for value in request.form.values()):
        flash("Something you typed has a hidden character that cannot be saved. Please type it again.", "warning")
        return redirect(back)
    if row_id is None:
        flash("Nothing to change.", "warning")
        return redirect(back)
    row = db.query_one("select * from gift_codes where id = %s", (row_id,)) if row_id and row_id <= 2147483647 else None
    if row is None:
        flash("That monthly gift code no longer exists.", "warning")
        return redirect(back)
    changes, errors = db.row_from_form(request.form, "gift_codes", required=("month",), only=("code", "month"))
    if errors:
        flash(errors[0], "warning")
        return redirect(back)
    if changes.get("code") is not None and db.query_one("select id from gift_codes where code = %s and id <> %s", (changes["code"], row["id"])):
        flash("That code is already taken.", "warning")
        return redirect(back)
    if changes.get("month") is not None and db.query_one("select id from gift_codes where month = %s and id <> %s", (changes["month"], row["id"])):
        flash("That month is already taken.", "warning")
        return redirect(back)
    db.execute("update gift_codes set code = %s, month = %s where id = %s", (changes.get("code"), changes.get("month"), row["id"]))
    flash("Edit gift code: done.", "success")
    return redirect(back)

@app.route("/owner/redemptions", methods=["GET", "POST"])
def part_gift_code_redemption_report():
    """Gift code redemption report: a custom part, for app_owner."""
    user = current_user()
    if user is None:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))
    if user["role"] not in ("app_owner",):
        flash("That page is only for the app owner.", "warning")
        return redirect(url_for("home"))
    from parts import _kit as kit
    from parts import gift_code_redemption_report as part
    try:
        if request.method == "POST":
            out = part.post(user, {k: request.form.get(k, "") for k in request.form})
            if isinstance(out, kit.Go):
                flash(out.message, "success")
                return redirect(out.path)
        else:
            out = part.get(user, {k: request.args.get(k, "") for k in request.args})
            # get() may send the person on too (keep a picked date in the address): Tiffin Service, 2026-10-29.
            if isinstance(out, kit.Go):
                if out.message:
                    flash(out.message, "success")
                return redirect(out.path)
    except kit.Refused as no:
        flash(str(no)[:200], "warning")
        return redirect("/owner/redemptions")
    except kit.DB_ERRORS:
        # A typed value the database cannot read ("5pm" for a time): a message, never a crash.
        flash("That could not be done with those values. Check what you typed and try again.", "warning")
        return redirect("/owner/redemptions")
    out = out if isinstance(out, dict) else {}
    # The page may read a key as data.rows or as rows, the way render_template(..., rows=rows) is written.
    names = {k: v for k, v in out.items() if isinstance(k, str) and k.isidentifier() and k not in ("data", "user", "request", "session", "config", "g")}
    return render_template("parts/gift_code_redemption_report.html", data=out, **names)


if __name__ == "__main__":
    db.init_db()
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
