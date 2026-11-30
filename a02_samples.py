"""Synthetic optional A02 values used in the first record of each complete-model fixture.

Numbers and labels are invented. No optional field here changes the registration
of a direction. Other records in the same file exercise omitted optional values.
"""

EXTRA_FIELDS = {
    1: {
        "Well_Status": "已完钻", "Water_Depth": 0, "Elevation": 12.75, "Elevation_datum": "SYN-MSL",
        "Elevation_Units": "m", "Completion_Date": "2020-03-20",
        "Bottom_X": 501402.25, "Bottom_Y": 3320452.75, "Basin_Name": "合成盆地",
        "Structure_Name": "合成背斜", "Geographical_Location": "合成试验区北部",
        "SITE_name": "SYN-SITE-01", "Cost": 1700.25, "Magnetic_Declination": -2.25,
        "Depth_Datum": "KB", "Operator_Company": "合成测试单位", "Layer_name": "SYN-B",
    },
    3: {
        "True_Vertical_Depth": 139.25, "Reflex_Duration": 128.12, "SEIS_Reflector": "SYN-H3",
        "data source": "合成解释", "ELEVATION_TOP": -120.75, "ELEVATION_BOTTOM": -134.95,
        "X": 501450.25, "Y": 3320410.75, "TVDSS": 120.75, "Conclusion": "合成层段",
        "Permeability": 1.25, "Porosity": 17.35, "Shale_Content": 13.5, "So": 32,
        "Strata_Type": "砂岩组", "Oilness": "油迹", "Lith_probabilith": "合成砂岩解释",
    },
    4: {
        "True_Vertical_Depth": 139.25, "longitude": 117.015039, "latitude": 30.014668,
        "Dogleg": 1.5, "ClosePlace": 270.75, "Displace": 12.70, "Sand_Name": "SYN-SAND",
    },
    7: {
        "Core_LEN_Oil_Saturated": 0.5, "Core_LEN_Full_Oiliness": 0.75, "Core_LEN_Oil_Immersion": 0.8,
        "Core_LEN_Oil_Stain": 1, "Core_LEN_Oil_Trace": 1.5, "Core_LEN_FLUO": 0.75,
        "Core_LEN_Gas_Bearing": 1.25, "Core_TAL_LENGTH": 13.05,
        "NO_Show_Reservoir_Core_LEN": 3, "NO_Show_Nonreservoir_Core_LEN": 3.5,
    },
    11: {
        "Strata_Name": "SYN-B", "Sample": "合成柱塞", "Sample_Type": "柱塞",
        "Rock_Sample_ID": "SYN-ROCK-001", "Sample_Orientation": "水平方向", "LITH_Color": "灰",
        "Oiliness_Grade": "油迹", "Sg": 0, "Overburden_Porosity": 16.5,
        "Overburden_Permeability": 0.95,
    },
    2034: {
        "Sample_Type": "柱塞", "Depth_Correction_Value": 0.25, "Log_Depth": 145.5,
        "Feature_Structure_Coefficient": 1.125, "Structure_Coefficient": 1.25,
        "Sorting_Coefficient": 1.35, "Skewness_Coefficient": -0.15, "Variation_Coefficient": 0.24,
        "Homogeneity_Coefficient": 0.87, "Lithology_Coefficient": 1.14, "Geometric_Factor": 0.97,
        "Pc_at_Shg_50": 0.75, "Median_Pressure": 0.75, "Mercury_Withdrawal_Efficiency": 28.25,
        "Permeability": 1.2345, "Threshold_Pressure": 0.07, "R_at_Shg_50": 0.875,
        "Max_Mercury_Saturation": 82, "Max_Pore_Throat_Radius": 2.25,
        "Residual_Mercury_Saturation": 59.25, "Applied_Standard": "SYN-LAB-PROFILE",
        "Archives_Num": "SYN-ARCH-8", "Report_Num": "SYN-RPT-8", "Remark": "合成压汞对照",
    },
    6: {
        "Lithology_Color": "灰白", "Oil_bearing": "油迹", "Fluorescence_Color": "淡黄",
        "LITH_Name": "灰岩", "FLUO_Area": 3.75, "Remark": "合成井壁取心记录",
    },
    16: {
        "TVD": 139.25, "Original_Seismic_Data": "SYN-VSP", "Porosity": 17.3, "P_wave_corr": 2.25,
        "LOG_DT": 85.5, "LOG_GR": 45.5, "LOG_Density": 2.36, "X_Offset": -12.5, "Y_Offset": 2.25,
        "Inline": 10, "Crossline": 20,
    },
    8: {
        "Thickness_MD": 14.5, "Top_TVD": 139.25, "Bottom_TVD": 153.45, "Thickness_TVD": 14.2,
        "HORL_Length": 3.2, "HORL_VT": 3, "EFFE_MT": 11.5, "EFFE_VT": 11.2,
        "DT": 85.5, "Mud_Content": 13.5, "permeability": 1.23, "Oil_Saturate_Content": 32,
        "Gas_Saturate_Content": 0, "Water_Cut_Saturate": 68, "data source": "合成测井解释",
        "Interpretation_SN": "SYN-INT-8", "Resistivity": 18.5, "Strata_Contact": "整合",
        "Reflex_Duration": 128.12, "SEIS_Reflector": "SYN-H3", "Remark": "合成解释表",
        "Code": "SYN-SAND", "TOP_TVT": 135.25, "BOTTOM_TVT": 148.75, "THICKNESS_TVT": 13.5,
        "GR": 45.5, "CAL": 8.25, "DEN": 2.36, "CNC": 18.5, "RT": 18.5, "RXO": 15,
        "EFFE_POROSITY": 15.5, "SXO": 75, "EFFE_PERM": 1.15, "HC_THICKNESS_EQUIV_HC": 3.25,
        "LITH": "细砂岩", "INTERPRETER": "SYN-ANALYST", "AUDITOR": "SYN-REVIEWER",
        "INTERP_DATE": "2020-04-11",
    },
    10: {"Color": "浅灰"},
    18: {"Color_Code": "SYN-BR", "Ditch_Show": "合成弱油气显示"},
    15: {"Oil-bearing": "油迹", "Color_Code": "SYN-GR", "Lith_Code": "SYN-SS",
         "Content": "干燥样品", "Oil_Content_Grade": "低", "Grain_Size": 0.25, "Remark": "合成剖面",
         "Lith_Desc": "合成细砂岩"},
    303: {"Line": "SYN-LINE-02", "Inline": 10, "Crossline": 20},
    308: {"Z": 410.25},
    315: {"Line": "SYN-LINE-02", "Xline": 20, "Inline": 10},
}

# No type in A02 and no matching A01 project field for these optional keys.
# The synthetic untyped candidates are retained in the coverage report only.
UNCONFIRMED_STANDARD = {"VDB_314": {"Inline": "001", "Crossline": "020", "Survey_Name": "SYN-3D"}}
