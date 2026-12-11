from dataclasses import dataclass

from app.domain.contracts import DEMOS
from app.domain.engine import evaluate
from app.errors import BusinessError, Missing
from app.jsoncodec import dump, object_value
from app.policies import get
from app.postings import lookup
from app.releases import active, checked_snapshot


# An example is one submission sheet (送验单).  A garment (样衣) is identified by its
# independent garment tag, which is also the product name on the material sheet; a
# hand-over may scan that tag many times, but each physical garment is still one
# piece.  A garment may carry several valid sign-sample sheets (for example the
# display counter and after-sales), each naming the reel that counter signed off.
_QUERY_FIELDS = ("query", "request", "input", "measurements", "measurement", "fit", "fitting")
_EXPECTED_FIELDS = ("expected", "expected_top", "expected_top_id", "expected_id", "top",
                    "reel", "reel_id", "coil", "coil_id", "signed", "signed_reel",
                    "signoff_reel", "sign_sample", "sample_reel", "proof", "proof_reel",
                    "signed_roll")
_TAG_FIELDS = ("tag", "tag_no", "tag_number", "hangtag", "hang_tag", "ticket", "ticket_no",
               "ticket_number", "label", "label_no", "garment", "garment_id", "garment_no",
               "garment_tag", "clothing_tag", "sample", "sample_id", "sample_tag", "style",
               "style_id", "sku", "product", "product_name", "衣签", "衣签号", "品名")
_SOURCE_FIELDS = ("source", "signoff_source", "signoff_place", "sign_place",
                  "signing", "signing_desk", "signing_place", "location", "place",
                  "department", "counter", "desk", "station", "role", "签样处", "签样")
_SHEET_FIELDS = ("signoffs", "sign_samples", "signoff_sheets", "sheets", "samples",
                 "sign_off_sheets", "签样单")
_ADOPT_FIELDS = ("adopted", "adopt", "adopted_source", "adopted_place", "chosen",
                 "chosen_source", "ruling", "signoff_choice", "selected_source",
                 "采纳", "采纳签样处")
_MEASUREMENTS = frozenset({"channel", "hand", "color", "quantity"})
_METADATA = frozenset(_QUERY_FIELDS + _EXPECTED_FIELDS + _TAG_FIELDS + _SOURCE_FIELDS
                      + _SHEET_FIELDS + _ADOPT_FIELDS)
_MISSING = object()


@dataclass(frozen=True)
class _Sheet:
    tag: str | None
    query: dict
    expected: str | None
    source: str | None
    adopted: bool = False


def _present(mapping, names):
    for name in names:
        if name in mapping:
            return mapping[name]
    return _MISSING


def _optional_string(value, label, numeric=False):
    if value is _MISSING or value is None:
        return None
    if numeric and type(value) is int:
        return str(value)
    if not isinstance(value, str) or not value.strip():
        raise BusinessError(f"{label} must be a non-empty string")
    return value.strip()


def _expected(value):
    if value is _MISSING:
        raise BusinessError("Each example is [query, expected_top_id]")
    if value is not None and not isinstance(value, str):
        raise BusinessError("Expected item ID must be a string or null")
    return value


def _query(value):
    return object_value(value, "example query")


def _query_from_mapping(entry):
    value = _present(entry, _QUERY_FIELDS)
    if value is not _MISSING:
        return _query(value)
    if _MEASUREMENTS & entry.keys() or "text" in entry:
        # A bare query object that also carries the garment tag or sign-off details.
        return {key: item for key, item in entry.items() if key not in _METADATA}
    raise BusinessError("Each example needs a query object")


def _tag(value):
    tag = _optional_string(value, "Garment tag", numeric=True)
    return tag


def _source_from_mapping(mapping):
    found = _optional_string(_present(mapping, _SOURCE_FIELDS), "Sign-sample source")
    if found is None:
        alias = _present(mapping, ("signoff", "sign_off"))
        if isinstance(alias, str):
            found = _optional_string(alias, "Sign-sample source")
    return found


def _adopted_from_mapping(mapping):
    return _optional_string(_present(mapping, _ADOPT_FIELDS), "Adopted sign-sample source")


def _sheet_from_mapping(item, query, tag, expected, source, adopted_source=None):
    found_expected = _present(item, _EXPECTED_FIELDS)
    if found_expected is not _MISSING:
        expected = found_expected
    found_query = _present(item, _QUERY_FIELDS)
    if found_query is not _MISSING:
        query = _query(found_query)
    found_source = _source_from_mapping(item)
    if found_source is not None:
        source = found_source
    found_tag = _tag(_present(item, _TAG_FIELDS))
    if found_tag is not None:
        tag = found_tag
    adopted = found_source is not None and found_source == adopted_source
    return _Sheet(tag, query, _expected(expected), source, adopted)


def _looks_like_query(mapping):
    return bool(_MEASUREMENTS & mapping.keys()) or "text" in mapping


def _signoff_sheets(raw, query, tag, expected, source, adopted_source=None):
    """Expand the several valid sign-sample sheets carried by one garment."""
    output = []
    if isinstance(raw, dict):
        if not raw:
            raise BusinessError("Supply at least one sign-sample sheet")
        if (_looks_like_query(raw) or _present(raw, _QUERY_FIELDS) is not _MISSING
                or _present(raw, _EXPECTED_FIELDS) is not _MISSING
                or _present(raw, _SOURCE_FIELDS) is not _MISSING):
            # A single sheet written as an object.
            return [_sheet_from_mapping(raw, query, tag, expected, source, adopted_source)]
        for label, value in raw.items():
            if not isinstance(label, str) or not label.strip():
                raise BusinessError("Sign-sample source must be a non-empty string")
            adopted = adopted_source is not None and adopted_source == label.strip()
            if isinstance(value, dict):
                output.append(_sheet_from_mapping(value, query, tag, expected, label.strip(),
                                                  adopted_source))
            else:
                output.append(_Sheet(tag, query, _expected(value), label.strip(), adopted))
        return output
    if not isinstance(raw, (list, tuple)) or not 1 <= len(raw) <= 100:
        raise BusinessError("Supply 1–100 sign-sample sheets")
    for item in raw:
        if isinstance(item, dict):
            output.append(_sheet_from_mapping(item, query, tag, expected, source, adopted_source))
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            sheet_expected, raw_source = item
            found_source = _optional_string(raw_source, "Sign-sample source")
            sheet_source = found_source if found_source is not None else source
            adopted = adopted_source is not None and adopted_source == sheet_source
            output.append(_Sheet(tag, query, _expected(sheet_expected), sheet_source, adopted))
        else:
            raise BusinessError("Each sign-sample sheet is an object or [expected, source]")
    return output


def _example_sheets(entry):
    """Turn one submission sheet (or a garment carrying several) into _Sheet values."""
    if isinstance(entry, dict):
        query = _query_from_mapping(entry)
        tag = _tag(_present(entry, _TAG_FIELDS))
        if tag is None:
            tag = _tag(_present(query, _TAG_FIELDS))
        source = _source_from_mapping(entry)
        if source is None:
            source = _source_from_mapping(query)
        adopted_source = _adopted_from_mapping(entry)
        if adopted_source is None:
            adopted_source = _adopted_from_mapping(query)
        expected = _present(entry, _EXPECTED_FIELDS)
        if expected is _MISSING:
            expected = _present(query, _EXPECTED_FIELDS)
        sheets = _present(entry, _SHEET_FIELDS)
        if sheets is _MISSING:
            alias = _present(entry, ("signoff", "sign_off"))
            if isinstance(alias, (dict, list, tuple)):
                sheets = alias
        if sheets is not _MISSING:
            return _signoff_sheets(sheets, query, tag, expected, source, adopted_source)
        if isinstance(expected, dict):
            # {"expected": {source: reel, …}} also carries one sheet per sign-off place.
            return _signoff_sheets(expected, query, tag, _MISSING, source, adopted_source)
        adopted = adopted_source is not None and adopted_source == source
        return [_Sheet(tag, query, _expected(expected), source, adopted)]
    if not isinstance(entry, (list, tuple)):
        raise BusinessError("Each example is [query, expected_top_id]")
    if len(entry) == 3 and isinstance(entry[0], str) and isinstance(entry[1], dict):
        # [garment tag, query, expected_top_id]
        return [_Sheet(_tag(entry[0]), _query(entry[1]), _expected(entry[2]), None)]
    if not 2 <= len(entry) <= 4:
        raise BusinessError("Each example is [query, expected_top_id]")
    query = _query(entry[0])
    expected = _expected(entry[1])
    tag = _tag(_present(query, _TAG_FIELDS))
    source = _source_from_mapping(query)
    adopted_source = _adopted_from_mapping(query)
    extras = entry[2] if len(entry) >= 3 else _MISSING
    if isinstance(extras, dict):
        found_tag = _tag(_present(extras, _TAG_FIELDS))
        found_source = _source_from_mapping(extras)
        if found_tag is not None:
            tag = found_tag
        if found_source is not None:
            source = found_source
        found_adopted = _adopted_from_mapping(extras)
        if found_adopted is not None:
            adopted_source = found_adopted
        sheets = _present(extras, _SHEET_FIELDS)
        if sheets is not _MISSING:
            return _signoff_sheets(sheets, query, tag, expected, source, adopted_source)
    elif extras is not _MISSING:
        # A third positional value names the garment tag.
        tag = _tag(extras) or tag
    if len(entry) == 4:
        source = _optional_string(entry[3], "Sign-sample source") or source
    adopted = adopted_source is not None and adopted_source == source
    return [_Sheet(tag, query, expected, source, adopted)]


def _sample_cases(rows, policy, actor, current, cases):
    """Evaluate one physical garment per case.

    Repeated scans of one garment tag are the same piece, never extra pieces.
    Several valid sign-sample sheets on that tag are alternatives for one garment:
    the garment passes when any one sheet's signed reel is the preferred reel, and
    the adopted sign-off place is reported on the release sheet.
    """
    groups, seen_tags, seen_sheets, cache = {}, set(), set(), {}
    for index, entry in enumerate(cases):
        sheets = _example_sheets(entry)
        if all(sheet.tag is None for sheet in sheets):
            # Without a tag, an identical repeated submission is a rescan of the same
            # piece; distinct pieces are expected to carry their own tags.
            signature = dump([[sheet.query, sheet.expected, sheet.source, sheet.adopted]
                              for sheet in sheets])
            if signature in seen_sheets:
                continue
            seen_sheets.add(signature)
            groups[("scan", index)] = sheets
            continue
        for sheet in sheets:
            signature = (sheet.tag, dump(sheet.query), sheet.expected, sheet.source, sheet.adopted)
            if signature in seen_tags:
                continue
            seen_tags.add(signature)
            groups.setdefault(("tag", sheet.tag), []).append(sheet)

    def actual(query):
        signature = dump(query)
        if signature not in cache:
            result = execute(query, rows, policy, context_for(actor, current, query))
            cache[signature] = result["items"][0]["id"] if result["items"] else None
        return cache[signature]

    output = []
    for key, sheets in groups.items():
        tag = key[1] if key[0] == "tag" else None
        evaluated = [(sheet, actual(sheet.query)) for sheet in sheets]
        passing = [(sheet, value) for sheet, value in evaluated if value == sheet.expected]
        chosen, observed = passing[0] if passing else evaluated[0]
        expecteds = sorted({sheet.expected for sheet in sheets},
                           key=lambda value: (value is not None, value or ""))
        sources = sorted({sheet.source for sheet in sheets if sheet.source is not None})
        matching = sorted({sheet.source for sheet, _ in passing if sheet.source is not None})
        # Either sign-off place may rule, and both accept the one release sheet.  A sheet
        # may be marked explicitly adopted; otherwise the adopted place is reported
        # deterministically without inventing a priority between the two.
        explicit = [sheet.source for sheet in sheets if sheet.adopted and sheet.source is not None]
        if explicit:
            adopted = explicit[0]
        else:
            adopted = matching[0] if matching else (sources[0] if sources else None)
        case = {"expected": expecteds[0] if len(expecteds) == 1 else (chosen.expected if passing else None),
                "actual": observed, "pass": bool(passing)}
        if tag is not None:
            case["tag"] = tag
            case["ticket"] = tag
        if adopted is not None:
            case["source"] = adopted
            case["signoff"] = adopted
        if len(expecteds) > 1:
            case["expecteds"] = expecteds
        if matching:
            case["sources"] = matching
        elif sources:
            case["sources"] = sources
        if len(sheets) > 1:
            case["signoffs"] = [{"expected": sheet.expected, "source": sheet.source}
                                for sheet in sheets]
        output.append(case)
    return output


def context_for(actor, current, query):
    context = {"actor": actor.name, "role": actor.role,
               "revision": current["revision"], "generation": current["generation"]}
    if "minute" in query:
        context["minute"] = query["minute"]
    return context


def execute(query, rows, policy, context):
    query = object_value(query, "query")
    if sum(len(str(key)) for key in query) > 1500 or len(dump(query).encode("utf-8")) > 16000:
        raise BusinessError("Query exceeds its size limit")
    try:
        result = object_value(evaluate(query, rows, policy, context), "result")
        items = result.get("items")
        if not isinstance(items, list) or any(not isinstance(item, dict) or
             not isinstance(item.get("id"), str) or not item["id"] for item in items):
            raise BusinessError("Invalid item list returned by search")
        dump(result)
    except (ValueError, TypeError, KeyError, OverflowError) as error:
        raise BusinessError(str(error)[:300]) from error
    return result


def live_search(db, query, actor):
    query = object_value(query, "query")
    current = active(db)
    if current is None:
        raise Missing("Publish a catalog before searching")
    rows = checked_snapshot(db, current)
    policy = get(db, current["revision"])
    context = context_for(actor, current, query)
    label = query.get("text", "") or ""
    if isinstance(label, str):
        context["lexical_ids"] = lookup(db, current["generation"], label)
    result = execute(query, [body for _, _, body in rows], policy, context)
    return {**result, "generation": current["generation"], "revision": current["revision"],
            "snapshot": current["checksum"]}


def validate_examples(rows, policy, actor, examples=None, current=None):
    current = current or {"revision": 0, "generation": 0}
    cases = examples if examples is not None else DEMOS
    if not isinstance(cases, (list, tuple)) or not 1 <= len(cases) <= 100:
        raise BusinessError("Supply 1–100 query examples")
    output = _sample_cases(rows, policy, actor, current, cases)
    return {"matched": sum(row["pass"] for row in output), "total": len(output), "cases": output}
