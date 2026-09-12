"""
The call list, rendered.

This is the thing the operator actually reads at 6am. It is ordered so the top
of the page is the call worth making first, and every lead carries enough on one
screen to dial without opening anything else: what they said, what they own,
what it's worth, and what to be careful about.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

DEEP_LINK = ("https://app.deltawholesalingsms.com/v2/location/{loc}"
             "/conversations/conversations/{contact}")


MAX_PARCELS_SHOWN = 6


def rank_parcels(parcels: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Most useful first: valued vacant land, then unvalued vacant land, then the
    houses. An owner with 26 parcels is common — a portfolio LLC — and the
    call list is useless if the three worth money are buried on page two.
    """
    return sorted(
        parcels,
        key=lambda p: (
            0 if (p.get("comp") and p.get("is_vacant")) else 1 if p.get("is_vacant") else 2,
            -((p.get("comp") or {}).get("value") or 0),
            -(p.get("acres") or 0),
        ),
    )


def _money(v: Optional[float]) -> str:
    return "-" if v in (None, "") else "${:,.0f}".format(v)


def _parcel_line(p: Dict[str, Any], indent: str = "      ") -> List[str]:
    bits = ["{:.3f} ac".format(p["acres"]) if p.get("acres") else "? ac"]
    if p.get("zoning"):
        bits.append(p["zoning"])
    if p.get("use_desc"):
        bits.append(p["use_desc"])
    if p.get("in_flood_zone"):
        bits.append("FLOOD {}".format(p.get("flood_zone")))
    if p.get("land_value"):
        bits.append("county land value {}".format(_money(p["land_value"])))

    out = ["{}{}  [{}]".format(indent, p.get("address") or "(no address)", p.get("parcel_id") or "?")]
    out.append("{}  {}".format(indent, " · ".join(bits)))

    c = p.get("comp")
    if c:
        out.append("{}  VALUE {}   OFFER {} - {}   ({} comps, {} confidence)".format(
            indent, _money(c["value"]), _money(c["offer_low"]), _money(c["offer_high"]),
            c["comps"], c["confidence"]))
    elif p.get("is_vacant"):
        out.append("{}  no valuation — no comps in the pool match this parcel's size "
                   "or location".format(indent))
    for n in p.get("quality_notes") or []:
        out.append("{}  ! {}".format(indent, n))
    return out


def _held_block(held: List[Dict[str, Any]], location_id: str) -> List[str]:
    """Threads that must not be cold-called, shown before the call list."""
    L = ["", "!" * 78,
         "DO NOT CALL — {} thread(s) need you personally".format(len(held)),
         "!" * 78,
         "  Probate, a death, an attorney, hostility or an opt-out. Per the",
         "  compliance rules these stop automated contact; handle them yourself,",
         "  or not at all.", ""]
    for lead in held:
        L.append("  {}   {}".format(lead["name"], lead.get("phone") or ""))
        for flag, why in sorted(lead.get("flags", {}).items()):
            L.append("     [{}] {}".format(flag.upper(), why))
        if lead.get("last_reply"):
            L.append('     "{}"'.format(lead["last_reply"][:160]))
        if location_id and lead.get("contact_id"):
            L.append("     {}".format(DEEP_LINK.format(loc=location_id, contact=lead["contact_id"])))
        L.append("")
    return L


def render_text(
    leads: List[Dict[str, Any]],
    held: Optional[List[Dict[str, Any]]] = None,
    location_id: str = "",
    as_of: str = "",
) -> str:
    L: List[str] = []
    add = L.append
    held = held or []

    if held:
        L.extend(_held_block(held, location_id))

    add("=" * 78)
    add("CALL LIST — {} lead(s){}".format(len(leads), "  ·  " + as_of if as_of else ""))
    add("=" * 78)

    if not leads:
        add("")
        add("No callable leads." if held else "No conversations with an inbound reply.")
        return "\n".join(L)

    for i, lead in enumerate(leads, 1):
        add("")
        add("-" * 78)
        add("{}. [P{}] {}   {}".format(i, lead["priority"], lead["name"], lead.get("phone") or ""))
        add("-" * 78)

        if lead.get("last_reply"):
            add('  THEY SAID: "{}"'.format(lead["last_reply"][:200]))
        if lead.get("last_message_at"):
            add("  last message: {}".format(lead["last_message_at"]))

        best = lead.get("best")
        bp = lead.get("best_parcel") or {}
        if best:
            add("")
            add("  >> OFFER {} - {}   on {}".format(
                _money(best["offer_low"]), _money(best["offer_high"]),
                bp.get("address") or "their parcel"))
            add("     market {} via {} — {} comps, {} confidence".format(
                _money(best["value"]), best["method"], best["comps"], best["confidence"]))
            if len([p for p in lead.get("parcels") or [] if p.get("is_vacant")]) > 1:
                add("     (best of {} vacant parcels they own)".format(
                    len([p for p in lead["parcels"] if p.get("is_vacant")])))
            if best.get("widened"):
                add("     comp rules were widened to reach a set — check the detail run")

        parcels = lead.get("parcels") or []
        if parcels:
            add("")
            route = lead.get("route")
            label = {
                "address": "COUNTY MATCH via address on file (confirmed)",
                "name": "COUNTY MATCH via name search — UNCONFIRMED, verify before acting",
            }.get(route, "COUNTY MATCH")
            vacant = [p for p in parcels if p.get("is_vacant")]
            add("  {}  —  {} parcel(s) ({} vacant), owner: {}".format(
                label, len(parcels), len(vacant), lead.get("owner") or "?"))
            ranked = rank_parcels(parcels)
            for p in ranked[:MAX_PARCELS_SHOWN]:
                add("")
                L.extend(_parcel_line(p))
            rest = ranked[MAX_PARCELS_SHOWN:]
            if rest:
                rest_vacant = sum(1 for p in rest if p.get("is_vacant"))
                add("")
                add("      + {} more parcel(s): {} vacant, {} improved. "
                    "Run with -f json for all of them.".format(
                        len(rest), rest_vacant, len(rest) - rest_vacant))
        else:
            add("")
            add("  NO COUNTY MATCH.{}".format(
                "  " + lead["enrich_error"] if lead.get("enrich_error") else ""))
            if lead.get("address_on_file"):
                add("     address on file: {}".format(lead["address_on_file"]))
            else:
                add("     no address on file — add one in GHL and rerun, or look them up by hand")

        if location_id and lead.get("contact_id"):
            add("")
            add("  {}".format(DEEP_LINK.format(loc=location_id, contact=lead["contact_id"])))

    add("")
    add("=" * 78)
    add("Confirm acreage and sale price against the Duval County Property Appraiser")
    add("before making any offer. Nothing here has been said to a seller.")
    return "\n".join(L)


def render_markdown(
    leads: List[Dict[str, Any]],
    held: Optional[List[Dict[str, Any]]] = None,
    location_id: str = "",
    as_of: str = "",
) -> str:
    L: List[str] = []
    add = L.append
    held = held or []
    if held:
        add("## ⚠ Do not call — {} thread(s)".format(len(held)))
        add("")
        add("Probate, a death, an attorney, hostility or an opt-out. Handle personally.")
        add("")
        for lead in held:
            add("- **{}** {} — {}".format(
                lead["name"], lead.get("phone") or "",
                "; ".join(sorted(lead.get("flags", {}).keys()))))
            if lead.get("last_reply"):
                add("  > {}".format(lead["last_reply"][:200]))
        add("")
    add("# Call list — {} lead(s){}".format(len(leads), " · " + as_of if as_of else ""))
    add("")
    if not leads:
        add("_No conversations with an inbound reply._")
        return "\n".join(L)

    add("| # | P | Name | Offer band | Parcel | Notes |")
    add("|---|---|---|---|---|---|")
    for i, lead in enumerate(leads, 1):
        best = lead.get("best") or {}
        bp = lead.get("best_parcel") or {}
        band = "{} – {}".format(_money(best.get("offer_low")), _money(best.get("offer_high"))) if best else "—"
        note = "unconfirmed name match" if lead.get("route") == "name" else (
            "no county match" if not lead.get("parcels") else "")
        add("| {} | {} | {} | {} | {} | {} |".format(
            i, lead["priority"], lead["name"], band,
            bp.get("address") or "—", note))
    add("")

    for i, lead in enumerate(leads, 1):
        add("## {}. {} — priority {}".format(i, lead["name"], lead["priority"]))
        add("")
        if lead.get("phone"):
            add("**{}**".format(lead["phone"]))
        if lead.get("last_reply"):
            add("")
            add("> {}".format(lead["last_reply"][:300]))
        best = lead.get("best")
        if best:
            add("")
            add("**Offer {} – {}** (market {}, {} comps, {} confidence)".format(
                _money(best["offer_low"]), _money(best["offer_high"]),
                _money(best["value"]), best["comps"], best["confidence"]))
        ranked = rank_parcels(lead.get("parcels") or [])
        for p in ranked[:MAX_PARCELS_SHOWN]:
            add("")
            add("- **{}** `{}` — {} · {} · {}{}".format(
                p.get("address") or "?", p.get("parcel_id") or "?",
                "{:.3f} ac".format(p["acres"]) if p.get("acres") else "? ac",
                p.get("zoning") or "?", p.get("use_desc") or "?",
                " · **FLOOD {}**".format(p.get("flood_zone")) if p.get("in_flood_zone") else ""))
            c = p.get("comp")
            if c:
                add("  - **{} – {}** (market {}, {} comps)".format(
                    _money(c["offer_low"]), _money(c["offer_high"]), _money(c["value"]), c["comps"]))
            for n in p.get("quality_notes") or []:
                add("  - {}".format(n))
        if len(ranked) > MAX_PARCELS_SHOWN:
            add("")
            add("_+ {} more parcel(s)._".format(len(ranked) - MAX_PARCELS_SHOWN))
        if location_id and lead.get("contact_id"):
            add("")
            add("[Open in GHL]({})".format(DEEP_LINK.format(loc=location_id, contact=lead["contact_id"])))
        add("")
    return "\n".join(L)
