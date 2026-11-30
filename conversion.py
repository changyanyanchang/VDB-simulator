"""Validate the synthetic platform's registered A02 JSON, LAS and SEG-Y exchange models."""
import json
import math
import re
import struct
from decimal import Decimal, InvalidOperation, localcontext
from datetime import date
from functools import partial
from io import StringIO
from pathlib import Path

# A02 column C followed by [wire type, decimal places, required]. Only these
# structural declarations are imported from the 19 enabled worksheets. The
# synthetic records and the native application's catalog are independent.
STANDARD = json.loads(Path(__file__).with_name("standard_json_fields.json").read_text(encoding="utf-8"))


class ConversionFailure(Exception):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


# §5.2 diagnostics are wire identifiers. Preserve the spelling/case used by V2.7.
ERROR_TYPES = ("SoftFileParseError", "DataFileUploadError", "DataFileDownloadError", "DataFileServerError",
               "UnMetaValueError", "ExchangeServerError", "DataModelMappingMissError", "SoftDataFormatError",
               "TransRecordsError", "TransAndSaveError", "ItemValueNUllError", "ExFileDownError",
               "NotAllowDown", "BotNotAllowNull", "BoNotAllowNull", "FileDownTimeout", "FileNotUpload",
               "SoftwareNotExist")


def malformed(detail):
    raise ConversionFailure("SoftFileParseError", detail)


def wrong_format(detail):
    raise ConversionFailure("SoftDataFormatError", detail)


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            malformed("Duplicate exchange JSON property")
        result[key] = value
    return result


def _json_records(stream):
    # Parse one array element at a time, even when the entire array is on one line.
    characters = (c for block in iter(lambda: stream.read(65536), "") for c in block)

    def token():
        return next((c for c in characters if c not in " \n\r\t"), "")

    if token() != "[":
        wrong_format("Registered exchange model expects a JSON record array")
    first = token()
    while first == "{":
        # Keep only one record, independent of the number of wells or rows in the file.
        record = StringIO()
        record.write(first)
        depth, quoted, escaped = 1, False, False
        for c in characters:
            record.write(c)
            if quoted:
                if escaped:
                    escaped = False
                elif c == "\\":
                    escaped = True
                elif c == '"':
                    quoted = False
            elif c == '"':
                quoted = True
            elif c in "[{":
                depth += 1
            elif c in "]}":
                depth -= 1
                if not depth:
                    break
        else:
            malformed("Incomplete exchange JSON record")
        try:
            item = json.loads(record.getvalue(), parse_float=Decimal,
                              object_pairs_hook=unique_fields, parse_constant=lambda _: malformed("Invalid JSON number"))
        except (InvalidOperation, ValueError, RecursionError):
            malformed("Invalid exchange JSON record")
        yield item
        separator = token()
        if separator == "]" and not token():
            return
        if separator != ",":
            malformed("Invalid exchange JSON array delimiter")
        first = token()
    wrong_format("Expected a nonempty array of exchange records")


def json_value(value):
    """Write Decimal as a JSON number without a binary floating-point round trip."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return "{" + ",".join(json_value(k) + ":" + json_value(v) for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ",".join(json_value(v) for v in value) + "]"
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def fill_wellhead_names(record):
    """A02 井头信息 L3. Copy within the row, preserving distinct valid identifiers."""
    missing = []
    for key in ("Well_Name", "Wellbore_Name"):
        value = record.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            missing.append(key)
        elif not isinstance(value, str):
            wrong_format("Invalid VDB_1 field " + key)
    if len(missing) == 2:
        raise ConversionFailure("ItemValueNUllError", "Missing both VDB_1 well and wellbore names")
    if not missing:
        return False
    key = missing[0]
    record[key] = record["Wellbore_Name" if key == "Well_Name" else "Well_Name"]
    return True


def normalize_keys(record, code):
    if code == "VDB_1":
        return fill_wellhead_names(record)
    if code == "VDB_3" and "Top_MD" in record:
        top = record.pop("Top_MD")
        if "MD" in record and (type(top) not in (int, Decimal) or
                               type(record["MD"]) not in (int, Decimal) or record["MD"] != top):
            wrong_format("Conflicting strata top-depth aliases")
        record["MD"] = top
        return True
    return False


def valid_number(value, kind, places):
    if type(value) not in (int, Decimal):
        return False
    if kind == "double":
        try:
            binary_value = float(value)
            if not math.isfinite(binary_value) or (value != 0 and binary_value == 0):
                return False
        except OverflowError:
            return False
    if places is None or type(value) is int or value.is_zero():
        return True
    digits = value.as_tuple()
    trailing = len(digits.digits) - len("".join(map(str, digits.digits)).rstrip("0"))
    return digits.exponent + trailing >= -places


def check_field(code, name, value, declaration):
    if value is None:
        return
    kind, places, _ = declaration
    if not kind and code == "VDB_17" and name in ("Facies_Code", "Description"):
        kind = "string"  # A01 project rows 159 and 160.
    if not kind:
        raise ConversionFailure("DataModelMappingMissError", "Unconfirmed wire type for " + code + "." + name)
    if kind.lower() == "string":
        valid = isinstance(value, str)
    elif kind == "date":
        valid = isinstance(value, str) and bool(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value))
        if valid:
            try:
                date.fromisoformat(value)
            except ValueError:
                valid = False
    elif kind == "int":
        valid = type(value) is int
    elif kind in ("double", "decimal"):
        valid = valid_number(value, kind, places)
    else:
        raise ConversionFailure("DataModelMappingMissError", "Unsupported wire type for " + code + "." + name)
    if not valid:
        wrong_format("Invalid " + code + " field " + name)


def derive_strata_thickness(record):
    changed = False
    for start, end, thickness in (("MD", "Bottom_MD", "Measure_Thickness"),
                                  ("TOP_TVD", "Bottom_TVD", "Vertical_Thickness")):
        if record.get(start) is None or record.get(end) is None:
            continue
        # A01 K33/K34: these are like-for-like metre values in the A02 file.
        with localcontext() as ctx:
            ctx.prec = 316  # exact binary64-range magnitudes at A02 depth precision
            difference = Decimal(record[end]) - Decimal(record[start])
        if record.get(thickness) is not None:
            if record[thickness] != difference:
                raise ConversionFailure("TransRecordsError", "Supplied " + thickness + " conflicts with its depth endpoints")
        else:
            check_field("VDB_3", thickness, difference, STANDARD["VDB_3"][thickness])
            record[thickness] = difference
            changed = True
    return changed


def derive_survey_coordinates(record, origins):
    origin = origins.get((record["Well_Name"], record.get("Wellbore_Name")))
    if origin is None:
        return False
    changed = False
    for key, offset, base in (("Coord_X", "DX", origin[0]), ("Coord_Y", "DY", origin[1])):
        if record.get(offset) is None:
            continue
        with localcontext() as ctx:
            ctx.prec = 316
            expected = base + Decimal(record[offset])
        check_field("VDB_4", key, expected, STANDARD["VDB_4"][key])
        if record.get(key) is None:
            record[key] = expected
            changed = True
        elif record[key] != expected:
            raise ConversionFailure("TransRecordsError", key + " conflicts with the registered wellhead and displacement")
    return changed


def validate_json_file(path, *, code, output=None, survey_origins=None):
    """Validate the entire input and optionally stream its documented wire conversion."""
    schema = STANDARD[code]
    required = {name for name, (_, _, needed) in schema.items() if needed}
    changed = False
    if output is not None:
        output.write("[")
    with path.open(encoding="utf-8-sig") as stream:
        for index, item in enumerate(_json_records(stream)):
            changed = normalize_keys(item, code) or changed
            for name in required:
                value = item.get(name)
                if value is None or (isinstance(value, str) and not value.strip()):
                    raise ConversionFailure("ItemValueNUllError", "Missing required " + code + " field " + name)
            for name, value in item.items():
                if name not in schema:
                    wrong_format("Unregistered field for " + code)
                check_field(code, name, value, schema[name])
            if code == "VDB_3":
                if item["STRATA_LEVEL"] not in {"界", "系", "统", "组", "段", "亚段"}:
                    wrong_format("Invalid strata level")
                if item.get("MD") is None and item.get("TVDSS") is None:
                    raise ConversionFailure("ItemValueNUllError", "Missing both MD and TVDSS")
                changed = derive_strata_thickness(item) or changed
            if code == "VDB_4" and survey_origins:
                changed = derive_survey_coordinates(item, survey_origins) or changed
            if code in ("VDB_301", "VDB_303", "VDB_308") and item.get("Index") is not None:
                value = item["Index"]
                if value < 1 or value != Decimal(value).to_integral_value():
                    wrong_format("Fault group Index must be a positive integer")
            if output is not None:
                if index:
                    output.write(",")
                output.write(json_value(item))
    if output is not None:
        output.write("]\n")
    return changed


def validate_las(path):
    header_item = re.compile(rb"^([^\s.]+)\s*\.([^\s:]*)\s*([^:]*)(?::.*)?$")
    numeric = re.compile(rb"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")

    def finite_value(raw):
        if not numeric.fullmatch(raw):
            malformed("Malformed LAS number")
        value = float(raw)
        if not math.isfinite(value):
            malformed("Nonfinite LAS number")
        return value

    version_seen = False
    wrap = null_marker = well_name = None
    section = b""
    curves = []
    samples = 0
    with path.open("rb") as stream:
        for line in stream:
            text = line.removeprefix(b"\xef\xbb\xbf").strip()
            if not text or text.startswith(b"#"):
                continue
            if text.startswith(b"~"):
                section = text[1:2].upper()
                continue
            if section == b"A":
                values = text.split()
                if len(curves) < 2 or (wrap != b"YES" and len(values) != len(curves)):
                    malformed("Incomplete LAS sample row or missing curves")
                for token in values:
                    finite_value(token)
                samples += len(values)
                continue
            match = header_item.fullmatch(text)
            if not match:
                continue
            name = match[1].upper()
            value = match[3].strip()
            if section == b"V" and name == b"VERS":
                if finite_value(value) != 2.0:
                    wrong_format("VDB log exchange requires LAS 2.0")
                version_seen = True
            elif section == b"V" and name == b"WRAP":
                mode = value.upper()
                if mode not in (b"YES", b"NO") or (wrap is not None and wrap != mode):
                    wrong_format("Invalid or conflicting LAS WRAP declaration")
                wrap = mode
            elif section == b"W" and name == b"NULL":
                number = finite_value(value)
                if null_marker is not None and null_marker != number:
                    wrong_format("Conflicting LAS NULL declaration")
                null_marker = number
            elif section == b"W" and name == b"WELL":
                if well_name and well_name != value:
                    wrong_format("Conflicting LAS WELL declaration")
                well_name = value
            elif section == b"C":
                curves.append(name)
    if not version_seen or len(curves) < 2 or not samples or samples % len(curves):
        wrong_format("Expected a LAS 2.0 header, curve definitions and complete sample records")
    if not any(c in (b"MD", b"DEPT", b"DEPTH") for c in curves):
        wrong_format("No registered measured depth axis in the LAS file")


def validate_segy(path):
    # Binary header format codes determine samples' widths independently of synthetic trace values.
    widths = {1:4, 2:4, 3:2, 4:4, 5:4, 6:8, 7:3, 8:1, 9:8, 10:4, 11:2, 12:8, 15:3, 16:1}
    size = path.stat().st_size
    with path.open("rb") as stream:
        stream.seek(3200)
        header = stream.read(400)
        if len(header) != 400:
            malformed("Truncated SEG-Y header")
        order = next((o for o in (">", "<") if struct.unpack_from(o+"H", header, 24)[0] in widths), None)
        if order is None:
            wrong_format("Invalid SEG-Y sample format")
        width = widths[struct.unpack_from(order+"H", header, 24)[0]]
        default_samples = struct.unpack_from(order+"H", header, 20)[0]
        revision = header[300]  # major/minor are separate one-byte fields
        extended = struct.unpack_from(order+"h", header, 304)[0] if revision else 0
        if size < 3840 + width:
            malformed("Missing SEG-Y trace data")
        if extended < -1:
            malformed("Invalid SEG-Y extended textual header count")
        first_offset = 0
        traces_end = size
        if revision >= 2:
            first_offset = struct.unpack_from(order+"Q", header, 320)[0]
            trailers = struct.unpack_from(order+"i", header, 328)[0]
            additional = struct.unpack_from(order+"h", header, 306)[0]
            default_samples = struct.unpack_from(order+"I", header, 68)[0] or default_samples
            if additional or trailers < 0:
                raise ConversionFailure("DataModelMappingMissError",
                                        "SEG-Y additional trace headers or uncounted trailers require a layout profile")
            traces_end -= 3200 * trailers
        if first_offset:
            if first_offset < 3600:
                malformed("Invalid SEG-Y first trace offset")
            stream.seek(first_offset)
        elif extended == -1:
            while True:
                text = stream.read(3200)
                if len(text) != 3200:
                    malformed("Missing SEG-Y end-text stanza")
                if b"((SEG: EndText))" in text or "((SEG: EndText))".encode("cp500") in text:
                    break
        else:
            stream.seek(3600 + 3200 * extended)
        traces = 0
        while stream.tell() < traces_end:
            trace = stream.read(240)
            if len(trace) != 240:
                malformed("Truncated SEG-Y trace header")
            samples = struct.unpack_from(order+"H", trace, 114)[0] or default_samples
            if not samples or stream.tell() + samples * width > traces_end:
                malformed("Incomplete SEG-Y trace samples")
            stream.seek(samples * width, 1)
            traces += 1
        if not traces:
            malformed("Missing SEG-Y traces")


VALIDATORS = {code: partial(validate_json_file, code=code) for code in STANDARD}
VALIDATORS.update(VDB_5=validate_las, VDB_2067=validate_segy)
