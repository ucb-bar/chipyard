"""Spreadsheet interchange for user-defined supply masters only."""
import csv
from io import StringIO


REQUIRED = ("name", "rail", "domain", "direction", "width_um", "height_um")
BOX = ("bond_x_min_um", "bond_y_min_um", "bond_x_max_um", "bond_y_max_um")


def columns(adapter):
    return (*REQUIRED, *adapter.supply_fields, "pin", *BOX)


def export_masters(adapter, masters):
    """Use the six required columns plus any optional data present in the draft."""
    adapter.validate_masters(masters)
    fields = list(REQUIRED)
    fields.extend(key for key in adapter.supply_fields if any(m.get(key) for m in masters))
    if any("bond" in m for m in masters):
        fields.extend(("pin", *BOX))
    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    for master in masters:
        row = {key: master[key] for key in fields if key in master}
        row.update(zip(BOX, master.get("bond", [])))
        writer.writerow(row)
    return output.getvalue()


def import_masters(adapter, text, existing):
    """Validate the complete draft before returning any rows to append."""
    if not isinstance(text, str) or not isinstance(existing, list):
        raise ValueError("Expected CSV text and a supply master list")
    reader = csv.reader(StringIO(text.removeprefix("\ufeff"), newline=""), strict=True)
    additions = []
    try:
        header = [key.strip() for key in next(reader, [])]
        if len(set(header)) != len(header):
            raise ValueError("Duplicate CSV column names")
        missing = set(REQUIRED) - set(header)
        unknown = set(header) - set(columns(adapter))
        if missing or unknown:
            raise ValueError("Use the CSV template. " + " ".join(
                label + ", ".join(sorted(keys)) for label, keys in
                [("Missing columns: ", missing), ("Unknown columns: ", unknown)] if keys))
        for values in reader:
            if not any(value.strip() for value in values):
                continue
            if len(values) != len(header):
                raise ValueError(f"CSV row {reader.line_num}: expected {len(header)} fields, found {len(values)}")
            row = {key: value.strip() for key, value in zip(header, values) if value.strip()}
            for key in REQUIRED:
                if key not in row:
                    raise ValueError(f"CSV row {reader.line_num}: missing {key}")
            if "pin" in row or any(key in row for key in BOX):
                if "pin" not in row or not all(key in row for key in BOX):
                    raise ValueError(f"CSV row {reader.line_num}: supply the pin and all four bond coordinates")
                row["bond"] = [row.pop(key) for key in BOX]
            additions.append(row)
    except csv.Error as exc:
        raise ValueError(f"CSV row {reader.line_num}: {exc}") from exc
    if not additions:
        raise ValueError("Add at least one supply master below the CSV header")
    adapter.validate_masters(existing + additions)
    return additions
