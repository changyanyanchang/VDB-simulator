"""Local scene-source wire model and the declared A01 column O field correspondences."""
import json
from decimal import Decimal

from conversion import ConversionFailure, STANDARD, json_value


# Only explicit scene column codes from A01 rows with a confirmed scene direction.
# A01 row 27's Top_MD is normalized to the A02 VDB_3 wire key MD.
EXPLICIT = {
    "VDB_1": {"Well_Path_Type": ("dev_com_well_basic_data_well_path_type_code", "井型")},
    "VDB_3": {
        "Strata_Name": ("dev_com_formation_div_strata_name","地层名称"),
        "MD": ("dev_com_formation_div_strata_top_md","地层顶斜深"),
        "Bottom_MD": ("dev_com_formation_div_strata_bottom_md",""),
        "TOP_TVD": ("dev_com_formation_div_strata_top_tvd","地层顶垂深"),
        "Bottom_TVD": ("dev_com_formation_div_strata_bottom_tvd",""),
    },
    "VDB_4": {
        "MD": ("rsv_deviational_survey_measure_point_md",""),
        "INCL": ("rsv_deviational_survey_sinc","井斜角"),
        "AZIM": ("rsv_deviational_survey_azimuth","方位角"),
        "TVD": ("rsv_deviational_survey_measure_point_tvd",""),
        "DX": ("rsv_deviational_survey_displacement_ew","东西位移"),
        "DY": ("rsv_deviational_survey_displacement_ns",""),
    },
    "VDB_16": {"MD":("exp_t2d_table_Depth","深度"), "TWT":("exp_t2d_table_TWT","双程时间")},
    "VDB_15": {
        "Lithology": ("exp_explor_well_litho_datatbl_LITH_Name",""),
        "Top_MD": ("exp_explor_well_litho_datatbl_Top_Depth",""),
        "Bottom_MD": ("exp_explor_well_litho_datatbl_Bottom_Depth",""),
    },
    "VDB_313": {
        "Strata_Name": ("YQT_SJYSWDZCWJS_Strata_Name",""), "Survey_Name": ("YQT_SJYSWDZCWJS_Survey_Name",""),
        "Inline": ("YQT_SJYSWDZCWJS_Inline",""), "Crossline": ("YQT_SJYSWDZCWJS_Crossline",""),
        "Z": ("YQT_SJYSWDZCWJS_Z_value",""),
    },
}


def registered_fields(code):
    return {wire:EXPLICIT.get(code,{}).get(wire,("sim_src_"+wire,wire)) for wire in STANDARD.get(code,{})}


def encode_records(raw, fields):
    def unique(items):
        result=dict(items)
        if len(result)!=len(items):
            raise ValueError("duplicate scene field")
        return result
    try:
        rows=json.loads(raw,object_pairs_hook=unique,parse_float=Decimal)
        if not isinstance(rows,list) or not rows:
            raise ValueError("scene slice must contain records")
        output=[{fields[k]:v for k,v in record.items()} for record in rows]
        return (json_value(output)+"\n").encode()
    except (KeyError,AttributeError,ValueError,UnicodeError) as exc:
        raise ConversionFailure("DataModelMappingMissError","Scene slice does not match the registered field mapping") from exc


def make_source_slice(seed):
    if seed["dataType"]!="json":
        return seed["content"]
    fields=registered_fields(seed["typeCode"])
    return encode_records(seed["content"],{wire:source for wire,(source,_) in fields.items()})


def convert_source_slice(seed,raw):
    if seed["dataType"]!="json":
        return raw
    return encode_records(raw,{source:wire for wire,(source,_) in registered_fields(seed["typeCode"]).items()})
