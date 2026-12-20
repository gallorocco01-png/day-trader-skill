"""Shared helpers for the dashboard, the scheduler and the simulated prop-firm account.

Standard library only, like the skills. The skills' own scripts are loaded as
modules from the folders next to this one, so the clock, the NYSE calendar,
the quotes and the order fingerprint are exactly the ones the skills use.
"""

import datetime
import importlib.util
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_MODS = {}


def skill_script(skill, name):
    """Absolute path of a skill's script, e.g. skill_script("trader-alerts", "alerts.py")."""
    return os.path.join(ROOT, skill, name)


def load(skill, name):
    """Import a skill's script as a module (cached)."""
    key = (skill, name)
    if key not in _MODS:
        path = skill_script(skill, name)
        spec = importlib.util.spec_from_file_location("_dash_" + skill.replace("-", "_"), path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        _MODS[key] = mod
    return _MODS[key]


def alerts():
    return load("trader-alerts", "alerts.py")


def utcnow():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0, tzinfo=None)


def parse_now(text=None):
    """ISO time -> naive UTC; no offset means New York time (same rule as the skills)."""
    return alerts().parse_now(text)


def ny(now_utc):
    """naive UTC -> naive New York wall clock."""
    return alerts().to_eastern(now_utc)


def market_status(now_utc):
    return alerts().market_status(now_utc)


def iso_z(now_utc):
    return now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default
    except (json.JSONDecodeError, UnicodeDecodeError, OSError):
        return default


def write_json(path, doc):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, path)
