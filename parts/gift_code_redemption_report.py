"""Gift code redemption report: a custom part of this app, written by Krish bhAI and kept in its plan.

For the app owner only: one row per monthly gift code showing its month and how many accounts successfully redeemed it, so the owner can see the number of successful redemptions. When there are no codes yet the page shows: No gift codes yet.

get(user, args) gives the page what it shows; post(user, form) saves what was
sent, through kit.save / kit.change / kit.remove only, and returns kit.Go(path,
message) or a dictionary to show. Everything outside the markers is DoneJi's.
"""
import math, statistics, re, json, collections, itertools, string, random  # noqa: F401  (the standard tools a part may use)
from datetime import date, datetime, timedelta  # noqa: F401
from decimal import Decimal  # noqa: F401

import db  # noqa: F401
from parts import _kit as kit  # noqa: F401

# part:gift_code_redemption_report
def get(user, args):
    if user.get("role") != "app_owner":
        raise kit.Refused("Only the app owner can see this report.")
    sql = ("select g.id, g.code, g.month, count(r.id) as redemptions "
           "from gift_codes g left join code_redemptions r on r.gift_code = g.id "
           "group by g.id, g.code, g.month order by g.month desc, g.id desc")
    rows = db.query(sql, ())
    return {"heading": "Gift code redemption report", "rows": rows}


def post(user, form):
    raise kit.Refused("This report only shows numbers. Nothing to save here.")
# endpart:gift_code_redemption_report
