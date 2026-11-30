"""WKT1 profiles and the synthetic wellhead registration's horizontal-coordinate conversion."""
import math
from decimal import Decimal

from conversion import ConversionFailure, _json_records, json_value


# The fixture is an explicitly registered relative-to-wellhead displacement model.
# The two A02 displacement columns alone cannot establish that convention.
SYNTHETIC_SURVEY_ORIGINS = [{
    "wellName": "SYN-01", "wellboreName": "SIDE-1", "crs": "EPSG:32650", "unit": "m",
    "offsetReference": "wellhead",
    "offsetReferenceEvidence": "synthetic model: VDB_4 wellhead E/N offsets in metres",
    "x": 501450.25, "y": 3320410.75,
}]


def index_survey_origins(registrations):
    if not isinstance(registrations, list):
        raise ValueError("Survey origins must be a list")
    result = {}
    required = {"wellName", "wellboreName", "crs", "unit", "offsetReference", "x", "y"}
    for origin in registrations:
        if (not isinstance(origin, dict) or
                not required <= origin.keys() or origin.keys() - (required | {"offsetReferenceEvidence"}) or
                not all(isinstance(origin[k], str) and origin[k].strip() for k in ("wellName", "wellboreName")) or
                origin["unit"] != "m" or origin["offsetReference"] != "wellhead" or
                not all(type(origin[k]) in (int, float, Decimal) and math.isfinite(origin[k]) for k in ("x", "y"))):
            raise ValueError("Invalid projected metre survey-origin registration")
        evidence = origin.get("offsetReferenceEvidence", "")
        if not isinstance(evidence, str):
            raise ValueError("Invalid survey-origin confirmation evidence")
        if not evidence.strip():
            # An older registration can still be opened for reading; it cannot
            # justify filling coordinates without a confirmed displacement basis.
            continue
        code = crs_code(origin["crs"])
        if code not in ("32650", "3857"):
            raise ValueError("A survey origin requires a registered projected metre CRS")
        key = (origin["wellName"], origin["wellboreName"])
        by_name = result.setdefault(code, {})
        if key in by_name:
            raise ValueError("Duplicate well and wellbore in a survey-origin registration")
        by_name[key] = (Decimal(str(origin["x"])), Decimal(str(origin["y"])))
    return result


GEOGRAPHIC = 'GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563]],PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433],AUTHORITY["EPSG","4326"]]'
UTM50 = ('PROJCS["WGS 84 / UTM zone 50N",' + GEOGRAPHIC + ',PROJECTION["Transverse_Mercator"],'
         'PARAMETER["latitude_of_origin",0],PARAMETER["central_meridian",117],PARAMETER["scale_factor",0.9996],'
         'PARAMETER["false_easting",500000],PARAMETER["false_northing",0],UNIT["metre",1],AUTHORITY["EPSG","32650"]]')
MERCATOR = ('PROJCS["WGS 84 / Pseudo-Mercator",' + GEOGRAPHIC + ',PROJECTION["Mercator_1SP"],'
            'PARAMETER["central_meridian",0],PARAMETER["scale_factor",1],PARAMETER["false_easting",0],'
            'PARAMETER["false_northing",0],UNIT["metre",1],EXTENSION["PROJ4","+proj=merc +a=6378137 +b=6378137 '
            '+lat_ts=0 +lon_0=0 +x_0=0 +y_0=0 +k=1 +units=m +nadgrids=@null +no_defs"],AUTHORITY["EPSG","3857"]]')
CRS = [{"code": "4326", "description": "WGS 84", "wkt": GEOGRAPHIC},
       {"code": "32650", "description": "WGS 84 / UTM zone 50N", "wkt": UTM50},
       {"code": "3857", "description": "WGS 84 / Pseudo-Mercator", "wkt": MERCATOR}]


def crs_code(description):
    for crs in CRS:
        if description in (crs["wkt"], "EPSG:" + crs["code"]):
            return crs["code"]
    raise ConversionFailure("SoftDataFormatError", "CRS outside registered coordinate profiles")


def projected_xy(lon, lat, code):
    a = 6378137.
    if not -180 <= lon <= 180 or not -90 <= lat <= 90:
        raise ConversionFailure("SoftDataFormatError", "Longitude or latitude outside geographic bounds")
    if code == "4326":
        return lon,lat
    if code == "3857":
        if abs(lat) > 85.05112878:
            raise ConversionFailure("SoftDataFormatError", "Latitude outside supported Web Mercator extent")
        return a * math.radians(lon), a * math.asinh(math.tan(math.radians(lat)))
    # Transverse Mercator, WGS 84, UTM zone 50N. Only the registered zone is enabled.
    if not (114 <= lon <= 120 and 0 <= lat <= 84) or code != "32650":
        raise ConversionFailure("SoftDataFormatError", "Point outside local UTM zone 50N profile")
    phi = math.radians(lat)
    f = 1 / 298.257223563
    e2 = f * (2 - f)
    ep2 = e2 / (1 - e2)
    sin, cos = math.sin, math.cos
    n = a / math.sqrt(1 - e2 * sin(phi)**2)
    t, c = math.tan(phi)**2, ep2 * cos(phi)**2
    delta = math.radians(lon-117) * cos(phi)
    meridian = a * ((1-e2/4-3*e2**2/64-5*e2**3/256)*phi
                    -(3*e2/8+3*e2**2/32+45*e2**3/1024)*sin(2*phi)
                    +(15*e2**2/256+45*e2**3/1024)*sin(4*phi)-35*e2**3/3072*sin(6*phi))
    x = 500000 + .9996*n*(delta+(1-t+c)*delta**3/6+(5-18*t+t*t+72*c-58*ep2)*delta**5/120)
    y = .9996*(meridian+n*math.tan(phi)*(delta**2/2+(5-t+9*c+4*c*c)*delta**4/24
                                          +(61-58*t+t*t+600*c-330*ep2)*delta**6/720))
    return x,y


def reproject_wellheads(path, source, target, output):
    output.write("[")
    with path.open(encoding="utf-8-sig") as stream:
        for index, row in enumerate(_json_records(stream)):
            if row.get("Horizontal_coordinate_system") and crs_code(row["Horizontal_coordinate_system"]) != source:
                raise ConversionFailure("SoftDataFormatError", "Declared source coordinates conflict with file")
            if any(type(row.get(k)) not in (Decimal, int) for k in ("Longitude","Latitude")):
                raise ConversionFailure("SoftDataFormatError", "Registered coordinate control fields absent")
            x,y=projected_xy(float(row["Longitude"]),float(row["Latitude"]),target)
            row.update(X=round(x,4),Y=round(y,4),Horizontal_coordinate_system="EPSG:"+target,
                       Coord_Units="degree" if target=="4326" else "m")
            if index:
                output.write(",")
            output.write(json_value(row))
    output.write("]\n")
