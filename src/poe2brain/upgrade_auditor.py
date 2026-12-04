# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Zero-install PoE2 Build Upgrade Auditor ('10D Budget -> Top 3 Upgrades').

Evaluates a PoB2 share code / XML / .build JSON in an isolated headless PoB2 scratch
slot, diagnoses build bottlenecks & per-slot upgrade headroom, and computes the ranked
Top 3 DPS/EHP-per-Divine upgrade recommendations with live Trade2 discovery and
graceful deterministic offline PoB2 fallback.
"""

from __future__ import annotations

import copy
import json
import re
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote as url_quote

import httpx
from pydantic import Field

from poe2brain.config import (
    CN_MARKET_URL,
    DEFAULT_LEAGUE,
    GGG_TRADE2_WEB_BASE_URL,
    POE2_PATCH,
    GameRealm,
    get_game_realm,
    normalize_league_name,
)
from poe2brain.http import BrowserVerificationRequired
from poe2brain.i18n import get_locale_catalog
from poe2brain.i18n.resolver import _AUDIT_BOTTLENECK_BY_CODE, _AUDIT_SLOTS
from poe2brain.models.builds import BuildStats, ItemUpgradeDiff, SlotStatWeights, StatWeightEntry
from poe2brain.models.common import Poe2Model, parse_unified_budget
from poe2brain.ninja.xml_inspector import decode_pob2_code_to_xml
from poe2brain.pob.bridge import Pob2BridgeError
from poe2brain.pob.cn import normalize_export_item_modifiers
from poe2brain.pob.service import BuildService, _to_build_stats
from poe2brain.pob.upgrades import (
    LiveUpgradeCandidate,
    _classify_topoff_slot_profile,
    _synthesize_topoff_pob_item_text,
    _to_item_upgrade_diff,
)

UpgradePriority = Literal["balanced", "dps", "ehp"]
PricingMode = Literal["live_trade2", "offline_pob2"]
CostBasis = Literal["live_buyout", "craft_topoff", "budget_target"]
UpgradeKind = Literal["live_listing", "rare_upgrade", "craft_topoff"]

MIN_DIVINE_BUDGET: float = 0.1
MAX_DIVINE_BUDGET: float = 10_000.0
DEFAULT_DIVINE_BUDGET: float = 10.0

CORE_AUDIT_SLOTS: tuple[str, ...] = (
    "Weapon 1",
    "Weapon 2",
    "Amulet",
    "Ring 1",
    "Ring 2",
    "Helmet",
    "Gloves",
    "Boots",
    "Body Armour",
    "Belt",
)

_NON_OFFHAND_2H_KEYWORDS: tuple[str, ...] = (
    "quarterstaff",
    "warstaff",
    "staff",
    "crossbow",
    "greathammer",
    "greatmace",
    "two hand",
    "maul",
    "greatsword",
    "longsword",
    "greataxe",
    "poleaxe",
)

_XML_XXE_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_LOCAL_SUFFIX_RE = re.compile(r"\s*\((?:Local|Shields|Jewel|Desecrated)\)\s*$", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class ExampleBuildPreset:
    example_id: str
    label_en: str
    label_zh: str
    summary_en: str
    summary_zh: str
    character_name: str
    class_name: str
    ascendancy_name: str
    level: int
    main_skill: str
    default_budget_divine: float
    pob_code: str


# Clean-room PoE2 0.5.5 example builds generated via headless PoB2 for 1-click clinic testing.
EXAMPLE_BUILDS: tuple[ExampleBuildPreset, ...] = (
    ExampleBuildPreset(
        example_id="amazon_ice_shot",
        label_en="Lv.90 Amazon · Ice Shot",
        label_zh="90级 亚马逊 · 冰霜射击",
        summary_en=(
            "Early-endgame bow mapper with un-qualitied bow, 2-mod ring, "
            "and 52% Cold / 19% Chaos res."
        ),
        summary_zh="初入终局的冰箭女猎手：0品质稀有弓、双词缀戒指、冰抗未满（52%）且混沌抗偏低（19%）。",
        character_name="Valeria_Frostbow",
        class_name="Huntress",
        ascendancy_name="Amazon",
        level=90,
        main_skill="Ice Shot",
        default_budget_divine=10.0,
        pob_code=(
            "eNrdPNty2ziyz6OvYPnUPkWxeReVcnZLlq8ZO9FISrL7lIIpSOKYIhRe7Gi29t9PN8CrREqgkjmTPXlg"
            "KLC70Tc0upugz__xbeUrzzSMPBa8PdFO1ROFBi6becHi7cnH6fVr5-Qff--cj0i8_DC_SDwfn-h_7_xy"
            "zn8oJHJpMBv6JIrekxV9ezJYkT9YcKK4SxISN6bhPX2m_iCJ2QObwfM58SMKjwuM2ySIQxpFJ4qPoG9P"
            "-sDEinjBhLlPNL4JWbIG1k6UmIQLGn_KmFW_wNizR18E4fcfpleTE-Dsl_ORTzY0nMQkViK4AFMgIVnQ"
            "S7KCKyARPwEMTTXV055h2ZZmmH3r5Gwv8kUSRvFxFCZrSmcF0qmlq1q_CXgU0qv5nLqx90yHoRcPlyRw"
            "iymtU71xniPAHxI_9ta-R8McRW-Cv92hrqlqo9ZcNwEH2ORIHwOXrNdlPahaE_KUxcS_HE0KWMvRTzXN"
            "6ut9p1kggcbiHK2Ru89evLzwwSrtJ0HUu0XgxfQ43BHzIhYcL1wZs1G-YeL7sFClYMc0ouEzib0qV820"
            "2erRC45R3QMJyJBFhX1MZx_oiIYQXOIKhnoAYUJdBvGojNLTT_t2X9Mlpqon0DjnvTen8pCtxEkR2nJz"
            "nBxXE1m41oSPY-gzCVtAtlJsitCGmzGEfDnICUt8Sci4CLia2Qh2Sb8Vfmw0r-CvZUDNboS8C0qLr7eH"
            "XhlQt5vZe2YYNw7LOw29xySmEoAY5q5uR8UOpjnmqdMzDb2vm82SjZabyHOJ_0C-eatkBdvOlDzRgjPd"
            "aI4A995iGQcQL5uQIaY1KuvaC-kxeEPmz5rwTMtoFBR2UxY1SuloRnOc84JbEsyynbnkf1ajai5J-BTw"
            "5ExuG4FtQRpjsvYgAynY0Kz9kB-DMJ3jGJw0SsjkLhhJC5Xq5r7Ezn2D0HeBWzjsPrI1MuybAFHGEKow"
            "BX30qTTO0WKP6YIG6YwbuT3nnlJ3eQPONSYyCxy320JXqrNXtwhc1u1eqjW63UO_itFCTYhYryZdPTX2"
            "YbXU1FVAw8VmsvSoX0hk92TAM9aGZC2ByVVdRpdSeXW-Vm5TRm2pFNy_5aBa8oS7fFsxnklU3v103bL3"
            "61gglNWr9Y095Gd0q-LSm92SQj3TDmUUst-x0PRb4oEsvn8EyrHzXdK5j3gMfQS26cOWSTG2ZmguVsMV"
            "S0KZHQuMKIArNjScQ2mJaByM6Sxx5RKmvAdw4TP3SVaQHIvruxXqII6J-3TJZgsqi8InaYVR5W-SrNfY"
            "-QGFyBLAbAsyDa9c31mHgT_Agi7HQqO_Ly3bmqA5OyqAtydQD-aa0lJsYWzP5OxNFLdmaW47laClZcmt"
            "-QABcwXbJ290PbByr6t5QyzjfF5CUPgYgZCTJ8_3i6lPTcOy9rTKIgpuMyYzL4keKLYRixy60SsS_4je"
            "Eseq776kBDnnSoTXEQkB5USJIFC4lN-J8sulymRZalDJzT1iL2CRJbY_JdLqMjTUCYXPN4oW0uCPjTT9"
            "CrjUBFfBDCoOMJT0HNsYddNcJPN5pDzC9R6cVij3wotpVynU7LLVI4nFc_iVhBFNfwgaU28F22YUXZKY"
            "KLO0mv1EQo8EscabzluDOh-MKAndZUa2-HVNfP8RomhK__yMN8nxbkh8N-JT3gXrJFYC3vpeeZH7BSXA"
            "FjY6Scj77lfX11fD6d2nq5TLMgr3ry9BsnrElq34H3kSkBOxTYLcvk_WEZ3lDXcPbrmHTijujDBZ8hgJ"
            "6Lcnnzz6wh9e0ph4fiRFDYrPrB1epsXpFM9kKEG25oYe-kWZ0NVqjZ5MZ-gXcizx3u8OM4ITzOnQ3HKa"
            "Eh37MimxPw5JFPNEVYbKkJe3ZSI4IifK3WpN_C3VpmPSpp5u1lQob1cpMTyLIJ3x5p4rr-DSK4CKbrKW"
            "ggwN3nev4oshGWTRPa9ip2NSWuWN-y2tijEp_6Iu2VSxxZAMcl7oVAnkwywA7UpRuvLpwPNx89yy7HsW"
            "cGeHKJIDyBB8gDgkNvMtgh_iJQ2zJzKUYJWITl-0s3qycSld8Q5MRU04IiUL7y-UUfmI3Kr3dlZsOiZl"
            "lkq9Xgll5SeSEXGLxDgJPJcPy-BnaV-FAh-TNGNaEFVMKMakNJEVxhUlpINSC42H7MEz82a70Wb74XcT"
            "5HXSD-ALK6EfQCavdqVoXfsketpabelYI3ocJnuwP0KF7sWb7yOC6_X7KOCy_T4KmDyupLDHO2nMeG_y"
            "UmDmKe32xAsaHY2fp79HUxBJ-tHovIaQ3jrAY7EMq9s78kffR2sSJ8ElqGT_qiiEOsCVROyQpyU22laC"
            "ivWfvrrZDW3iwfcTgjTgVjbfbKSUF_m3lPh4fIH530dw-92VhAkaaWGvNlmTYJZR-9Amy2_WHosjIMqr"
            "t0vsCUffxSVs_6tNic75WVYOng9ZMPcWChHHffiPCY2xoOPz5SN8AjHIy2WXLpk_o2FaFQ6XWNlhgRLt"
            "FIV18BOXQcnaBmEJW2QLeHy77qH0QxaGyRq7tsNwAwR4qMkJqM0UZnTFgmsWrnZm3YNEUdNZ8pIhOGr2"
            "2rgRhXe_smo2wzMcWwYty7UytEPsYdNwe6q-bUlgjdCxcu4kELZZsw7yVjpBliNJ4OyoTmYi7It_poS_"
            "Ld42sn6IQNpQh3U4JkF56t5BTFBJVcKDk-X5bO6DWu-QWrD53N7MiNXKzOWGuLSZ-ZnM0gLRD8FnLej2"
            "AuWoraTa6ZJLi1Z94dKG07TnU_jRnqlW-bHJYRJCqhVXa78iVEnRuPRgj0Uqg9WKoUFnUjG2hsANXMiM"
            "HkMDU6yA4ptjoONvWmLzFt7mY3Q8AQ-TKd7sc5-GLAniCfXnJSJ7zBd5C8__MOdJ684Wk6ENkyhmqwc2"
            "8-YwHS_5FFDWo19s4rEX-5QXYAT4EpvtLxz5rAabb9Bn-Q4t9nX-C2_vVmsWxgr9hv_h-4BNnnokEb0B"
            "j4Nsls7uYrqa0m9xygLPDnAsSlMCvE8TAiVashds1WXWhmwz4xxIihNtEE_XLOAYgeeLJAJplPOHMYHg"
            "u3mjjAfjq84EtB_EoMpB6HbAirDpLuDXBXvp_JYQnwOqHR4wxvTrG6XX64BovudCYolPbOdvihe4ISVg"
            "eyVbfYpYfp3BbBYpmq3ETDFUBbek7ImmlfFEc1XhS5ArHDTN43rKtxLiD3wflLtBBUI_CGHsQpyfoWaq"
            "KtJrVPQrpQEoxI87oxBSy5nyWwKWCUtKsbSyUrSOpjYK90p3UBuXYHOKcwgVcQ1p-rb-cFRgR3-pVowa"
            "rVwm0ZPyyYtY2IFikz4yhl40JOtOulu-UQxTrXciR6060SvLQlFXojJQsHeAivobDmIsU8Q2gLv2D9JD"
            "nZRm3fJ48eYxOC6JYXFs5iQEGd8R_C6hJKahdkT8V8QG8Eaxe4XgutoRXzKAqBNl0hknAX2jQKQmqLC7"
            "EMoJHGocL9RmVNRmdP4NMQCStfg__w4B8D-GXfE6ngV3lZRNBeoZpcLlNvoFhA8KvL8y1R1jyIFixwZ8"
            "3yqzkU0vTm50Xml2jalNtdbUrwzhAnk2sNcPzIN-YB2EsA9C9OR8yarxpU_eGgx7E3rrDki6Ui5C2MjC"
            "qORIVa8pDK9p1fUiwirXveaUw2o5YGhmcxDq1xjBMLmyObWKEdQWRviTgtKPMHWdmewaM332YKVM4tCb"
            "wdoDC80g9rO4ZCbLljSTUdkGsgMPmQ1godQYwW5YCeZ_gxHqVNyri6oxCZUpg4xjwny4HUAeCBG1KdJp"
            "oCyuK_EyBrQhfsWQBC3iZScNQ3eQx_i-t6BcY321Zkuxa138v92LnRoVX4cswo3L8zsTsl4vuUNhBC65"
            "q76lZN2qVQ-PNjxrASs0BJtXjvwOnpnh_2VE6dfYAioWL1DuGVt3xLZetcOWr4vgjgoy9-WDrwx9V-Oa"
            "_pc6eJ1CNLVGIzdeOPNp55aS541yQSG15u9qlInPROgs5dbboUAk0MXi17Qa19P6QhHYoKsGUv1PzCr_"
            "hBha9H63y9O9Rd8v56hKxQMKdwIbb0ePH8f3eGRJ1M0CT8lL5AqKuhdFmbyQdS2evg9Pbz-V3jyVUYt3"
            "S_0VjWsRzFqECzbbKOW321tYVi3WjQ_7eVSLYDdMw-J6-F4tvNgUaxGcWgQMKw3G7DcjtDEJRzBqEbR6"
            "DFzbLSYQUUBrjaG3xjBaYPB3y624EhhtuBq0lHvQUup7umhFH-Fz-liHchys_sRX--9ZgG_MYfB9adXx"
            "ilX5H60FYmn1_RDsNkyLNXzUtLCWq3gibmeNQN7Dw7v3LKb84CeOZj_OeUMQz6i-DGbPuAFNGfOjvEOI"
            "H8oHxbvKGY2geCbpMRxfvH8958f4sj5herQzTs-s8h3ihq7uxV9UCFi4yj-NLD9P6xixb_AGI9iduBt4"
            "VHDD-47JGhuZMI6HCuHZ4P4ezzfzoehiczmaZL3IyuA1dhqq34yLF6kpv5X3muIE9VZTFgooP5nRuyA9"
            "Zp2N--QRRSvO-uKfjBgUyuCa2Brjr13TE7x4vjdlmOKxXn4vWr7nwL7iiheXqQbVk2yg9A7ZxTY1Jyd4"
            "Bnd6JH5OtzyoVwdz6RZiDT7QmMxITITfnMH8Z5xhuAEBhXzpX8fQVbFE8VuUsvhfM1MiAD8ljIRTbHHA"
            "Go9Q81PMpSep0_9fypwKopXleIAF4UGeO6WrNSsJo_4k_PGM-i6YJ-I94E_HH3amQX0QCcmKf8f4l3LY"
            "6NXRWRFIwAHxuP70hdWLlJ3nV-7uKuIUzp3SSgkJH-fkqm6OD1NQfPqTqmPos4gO-fcKjSrhMIoAOqiW"
            "EsF61ZQAdtRzLuJPq7jM95A0LLcJx2Lv2QnI2e4Dm26pVMm_qUnLoLQe_hkjt9B6yucFe2kI4fBkO4SX"
            "rcm_6wSYmhC-M8FPY7ssExCmmoaUvun1e_2f0UoD_hesIAfb8PBOhac12OrK5y1ciLSTJMTjBbUmE38D"
            "axp6iwUNcxSOUWPFgoFajF2jprdZqinyQLxFPWf5IGc3PUWGP8p_qSvtCJCS5DENA8KZz_4cl5b-ka60"
            "3hT3JTgHXSKC35v0-wBeO7AZJoearmtdvafqXUO1ra7pmGbXsmyji07QddS-3u3rfbOrqX2139U0R7e7"
            "mtFzjK5mGqba1WzT5lcHnvZ6-LSvqQDfN029q6uOAeQtrad2dbvn2F3dAepw7QNhvW85eHVMA2fvW3B1"
            "dLVrGKoFI1YPx62-0-sajob3Tg94MjVdU-HaM-yuafRMvPZ1o2sCIyCA6eC4rfa0rtnTLIDsGZqOgqkw"
            "4li207VU0-rDtQczWrZtaXAFpruWo2oGXEHWrtVXdYDs6w487TtwtVXb1ru2rhs9XDvYzSHhZlC1FV9k"
            "YBRa-ttn6QumcyjaxKJaxvE6enN29vLycrom8ZLN6TfPp6cuW52tgRA4xWvuoa-R0tkA_l0sFhcPL9Pr"
            "ITPvX4_vo-vHaP7rt9fuuyvzazAxN-9nrnlxdfHw241_PXr6uph8eTf-p_5uQn599_z77fXANS31yZgH"
            "9GZycfuvZP77uw8fv1izHht9_Wp-Tabh7_rzu_uRkQxtU71Xx8-Pv9-QvnZvPPWgGLjvW-tp8ESDdW_0"
            "-Mftb4OB8PNMovP0rWnq_3iyE9_JRGkMyb8oyR5AWfPtvfA_jHBxfh_FYXqf-tuOj5W9SHhF6gNl-6YW"
            "BKvlS7LCE6xEWGd8SeJCzBYkfluXfiI4iUPOT_M5jj8Yy2o2Q_z6Jw8tePevNJc7P9v5a3z_Cx9zTy8="
        ),
    ),
    ExampleBuildPreset(
        example_id="stormweaver_spark",
        label_en="Lv.88 Stormweaver · Spark",
        label_zh="88级 风暴编织者 · 电球",
        summary_en=(
            "ES/Mana caster with entry wand, un-qualitied focus/circlet, "
            "and uncapped 24% Lightning res."
        ),
        summary_zh="护盾回蓝流电球女巫：过渡法杖、0品质法器与头环，且闪电抗性严重未满（24%）。",
        character_name="Aurelia_Arcstorm",
        class_name="Sorceress",
        ascendancy_name="Stormweaver",
        level=88,
        main_skill="Spark",
        default_budget_divine=10.0,
        pob_code=(
            "eNrVXFt32ziSfm79Ch7PmXmJ2hYpUpesM3NkyY61ayUeSUl69iUHJiGLa4hQSNC20qf_-1YBJEVKpATa"
            "2elsHhQSrK8A1A2FIujzfzyvmPFIw8jnwbsT87R1YtDA5Z4f3L87-TS_-rV38o-_N85viVh-XFzEPsMn"
            "1t8bv5zLG4NELg28ISNR9IGs6LuTmeDh6okS4HliuEsSElfQ8IY-UjaIBZ9wD4gWhEUUHudgPHRpSKPo"
            "xGBI--6k1zsxVsQPZtx9oOJ9yOM1DPDEECS8p-JzOuTWV2h79OmT4vzh4_xydgLj--X8lpENDWeCCCOC"
            "n3cnAxgTuafXvgAEYTGQW63eqXNydpD-Ig4jMSIruNTDzdaUehmpedrvOV3TtuRvuwp0G9LLxYK6wn-k"
            "w9AXwyUJ3G2HrSpcXdpJzIS_Zj6q5xj99R5rs1VJPOeCsNHtLKO1Tfu0ZR2duMJxcXw4X3yxvGAg2xf0"
            "gtjxfeAL-kLwLfcjHrxifnlotYZixsDBtGinNKLhIxF-cVjVvPnqzg9eJL0JCciQR1sddXqHSG8pOHMg"
            "CojWEcCMuhwCSR5ith0YXOY8Gj2W86ns-sZfUH3KWrNKAHVH87J5XM506WozftmAvpCwBmUtwSaAOqOZ"
            "QuTWo5zxmGlSim387FpVVCP6vKWq9uNvebrKZWUcbMfVcw5wyxOa1X4zoo8cg8fxyc5D_y4WGguMjHWX"
            "17fbydhm-9TsOrBewkjsysVvuYl8l7AJefZX8QrWnTl5oNuRte1-p9pt7pcigKBZBbZtq1JaV35Iq3Cm"
            "Zfc61cGUeS8DLgmPKufZ71YOdUTCh0AmSHoLAwR6bcRs7Ye5rMg0ncOUn4Iw6eMlmMTfdZIKjIk5Wzbb"
            "B3Iu9y1SjwP3uCshYdkcDnSAkCkEHcwJ7xjVxrx42lN6T4Okx43e6nFDqbt8DznzlOh4Ky6c24himgdl"
            "i8R52R7kWiLbA_yLiBpiQmC5mBzr1DqEqimpy4CG95vZ0qcsZy39XlsHkA5uSNZaWCnuPIO82Ls9vS5r"
            "2U4eWlMyuBzrUdUcEy7adafxSKL8etY7LGFFnReudYi1R3W3WRMKm5RaiNuQ_w9u_Vg9GMyDsfqIF_Y2"
            "oguGMI6mAeutNkK3g0G44nGoNQn3rSLOa6_tHEsv1CZ-Sr3Y1Ut8sh35BePug-48MpSUdi3oQAjiPoy4"
            "d19PpbUQxfHN4vUaCy8gEF0GmDVBkuHnEuWuc5z4I7hxPgjavUPZlXYHW-LdDnpHc8adTixbE7HbU-tg"
            "urfTS7urQa3dQ6bNCYTJFaycsvw04fkKlNWpXnzzqC9LCAqfIpjm7MFnbNv5abvbO1S6iigYzpR4fhxN"
            "qID7rZIr7SJmLykXSVh5NSXhKIduRPh7S0KAnBgRhAqXyqvEZyA1rtvzLX8ClSyx_KiRUuepId3fKr9y"
            "YiENvm-0-RfItTq4DLw4RAfX7mMXUdbNRbxYRMYd_N6A1aKIXb66IyK7i8OIJjcKMfdXsEBG0YgIYnjJ"
            "JvQzCX0SCFOWeHcaLdkYURK6y5Tt9u6KMHYHQTPhf34mC9N4NSTMjWSX42AdCyOQleaVH7lfcbxYMEaD"
            "CGWt-_Lq6nI4H3--TEaZh0hb-hrEqzusmqr_cUyKcqYWRZg3Y2QdUS-rb_twKa1xRnEdhM7iu0hRvzv5"
            "7NMn-XBEBfFZpMUNdoxpJTrPS_LZPtPhBCmZG_poBXlGl6s12i310Ar0hiRLt3uDUSPBxA3VrScpVTbP"
            "s1LL4ZBEQmajOlyGciObZ4ItelMZr9aE7Yg2adNW9Xyzpkp4-0IR8CyC5MVf-K6-gHNV-IJsXHAt4m60"
            "eMiyeRGvmnTAqvRdRCdtWlKVZfcdqao2LfuiLtkU0apJB5ztZooMsmYe4NsgHU6XjA58hivljmY_8EAa"
            "O0SRjECH4QTikFq7dxh-FEsapk90OIGXqAJdtOc9abuWrGStpSAmbNGai6wk5KGyRc_r_T2PTdq01FLY"
            "mRdCWf6JZkTcYTGNA9-VzTr4NMsrcJBtmmpMtj8FFao2LUmku9-CEJJGLUeTIXvwyH1vP9rsPnw1Q7kt"
            "-gHjwo3PD2CT7W21eF0xEj3seFvSVgkXYXwA_Qm2477YvI4J-uvrOKDbvo4DpoorLfR0L42ZHkxetsgs"
            "gd3t-J5GL8Znye6LOaiU_MVwuWPQXjrAYnHPVbZ2ZI9ex2sm4mAEIjnsFdtJHRmVRuzQ56UW2loTVf6f"
            "vG_ZD23qwesZQRpwrZtvVnLK9vTXlDA8e8DZ6xjuvnDSUEElLyzIxmsSeCm3j3Wy_GrpcREBU7l7G2Hh"
            "N3rVKGH5X21yfM7P0u3g-ZAHC__eIOqsjbyZUYEbOtlf1iI7UI1yc-zSJWceDZNd4XCJOzvcoER7m8Iy"
            "-pnLYctaB7CEJbIGPb4R93H2Qx6G8RprtMNwAwxkqMkYtKo5eHTFgyservZ6PQCiKOk0eUkBvVanfQQi"
            "i13pbjbFtdM3p4dhaa6Vwo4ND2uEu131O44G6hYNKxudBmB3aM7RseVOcGUgDcye6HQ6wjL4F0rke-Fd"
            "JVvHGCT1c_DDKQnyXXePIkEkxRke7SzLZzMbNLvHxIK15vpqRlQtNefr39pqlkcgcw5iHaNPK871J5RB"
            "a81qryiuPbXi-5U6I01qPls7OtDVKju5OIxDSLVEce-3DVVaPEY-rLHIZbBacVSopxVjSxi8hx_i0Zfw"
            "wBQroPiGGPiwTU20LOFtPkUvZ-BjMiWLfe7DkMeBmFG2yDE5oL7Iv_fZx4VMWveWmBQ2jCPBVxPu-Qvo"
            "Tm75DBDWHdsu4sIXjMoNGIFxqcX2Fwk-K0HLBfosW6HVui7v8HK8WvNQGPQZ_8Pa_yZLPeKIvgeLg2yW"
            "emNBV3P6LJIhyOwA26IkJcDrJCEwoiV_wlJdqm3INtORA0t1Cg3i6ZoHEhH4TCURyCOfP0wJBN_NW2M6"
            "mF425OsHY8q9xkCABVDP-AKZT-OfMWGSqNWQwWJKv-E1zIr5LuSUeGNbfzX8wA0pAbUb8gWeodyu8cY0"
            "BDck0uALg8CTzKUTSlmFjBpmgQmWVw3piFLsIG8Z3ZPRGyHe4CugzBgKFNZRivY-xfkZyqcoKKtEUFfg"
            "V54x5yvauIb5gK15xhV346ihfN9Qzv_W6HfLpdcxi-J7Y7dQSCuVDhsFLo03FsgFnuIqbqggiGvWD5JK"
            "2ZzbJXOe-AHoJORPQWP-BGnq0A9dRsXujDt9LXt54xyccE9OGEPXv2fCdsmEBxSjkPGZRgI3dY1r-kzD"
            "v4FLRf8RgZPc0b2pd5zt3K1WQ30hANOdGbPGFPzprQExGTw9NMYhbBywqbJ9K7l2QXTtxu_g7ZCWiT9-"
            "D4Hwj3Yn7zQq320aSZZigP_uCHcHfgGBgsLgdywQSzaapFibaZgtJz-MHX2aPeeAtu1WqbbftHt6Zm8f"
            "tQLnKEXnKEVXz5KcsrjqsweIFrG7bMx5GBjvGX-ke7HCbJkF86n2ne4haRYfSj2-QRsplbD9fxhYjofb"
            "43osk3CnRMLvCaPGjPnrNQ2jxkyE5MmYge3DIrsv5q6emNutvEWn5xGSFemwDhJ578r1TVsF8u3y9_9G"
            "6N0Sod_EIBADcnkPYgREO0ZCYwBZHCwKVdHLhFggBadepUCkV3cCUph7sYRYIO_HgYC0wL-nUmoHRW2a"
            "-8HIKuQR2GTII3tUFQ0NfGn7E8n7RwSrMp31ykIRfgZnXGBaN-dr8t2Yghnm1GV2dtRlOdUma9l5OW9J"
            "0sSvGPWlalIX2AtFlloEZBXl53SL42oqU0K_RAmjGHNgzteNG_I9Zv6uElp7OtiXo1US5k37zw8vZTIw"
            "W2WWSKJlY0qelr5HjQvKREO-ooEozlX8rV7_INkoWePscsMyu3-uYe0IZFu_3d1iHty4_XKOcjF84DBW"
            "aLy8vfs0vcFjR2rvq3BGts0tQFoHIcbsiaxLcdYhnFW_K6u6q3Yp7pqyFRWlALsUcMG9jZF_Q72DckpR"
            "KikrBXQquuGinL5bSq-WxlJArxSAUaFCmf1qQB2VSEC7FGCWI9BRa3SgXNqsjbBqI9o1EPL9cK1RKUSd"
            "UQ1qzntQc9Y39L4Wf6TP-OMOU2JwX6c-dP_AA3zrDY0fcl4n96LGX8wawJz3_RB0nUErH35Rt-DLRZyK"
            "22kxT9bh8OoDF1Qe3sTW9OZcFvUgJ-VPA-8Rl5c55yzKqnwE9iXB9n2jRyPhByQ5SsPUO9RzVQRLan3J"
            "8UyRnDuVK8R7urpRf4MggCQu-yox_zzZ2Kh1QxYJQe_E3cCj7Whk7TBeYzES2vFgIDwb3NzgeWTZFF1s"
            "RreztJ5YaLzCrLv4zbZ6GZqMt_BuUp143imsQsLIYo-Og-RYdNrOyB1OLTkCjX9hYbCVhBTDTpt8b5oc"
            "wcUDusloKZ7LldeqZnsOYzdc9eYxEV_rJG3IvQR2sc4s2akBgy3dEZbxzTdaxcZsavfKASdUEI8Ioozm"
            "DGV3JkcMV8n0kr8lYbWUe-KXI9nUv6U6xKfyiO_YSx6qk9B41lkeQM7aE0v_d841mYGZn8AgdAl40Jyu"
            "1jw3j9afMLxDqshMf8gDEXIGsBF4ZJh-fVM2tS2pUaDNTTKnK9VDKfsSFZbSJTx-VtHlvm6OhPwKrkxq"
            "251IRnZIYLtMS2S1S_KTi-nWx69G58uQVriMIjDG4_Fh0Sg6JZCEXU4q6mlCqh7_HBFhHERrPzmqtR8Q"
            "zlVYrLVYyIUtWSvqLBNqQSxfKLLvcOYgubem1etZP9Hika0dA_k3jSC72FwyWYskTJZztqLv52WfERkJ"
            "Val9FVmVeFxlr3s6TC7TlEnlM3iJYk3zGjm05EQT3uT_UlOysyVZj1gHDAOiHCH9S0xm8geakp2Wus4R"
            "dtEEZHBIDqvLJJh7mOX0nF7TMtvwYzl2Ez-sarZbttls96x20-62-81er9Nt9ju21TRbptNpSmtomnan"
            "A9c9u9UFaNsErGWbffjtWSbw6TutpgU_VrPdacMv0EG7bTkWXNt2z24Cg5aNXQAHu-s4TtPud51-0zGB"
            "a9OxbBiP0-70u00HAPDba_fgt9_tO82O3e31mx38oxVot1giIOFmUBScNHABks79CarkZcQ57ASUPS-F"
            "WEdvz86enp5O10Qs-YI--4yeunx1tgZGoKFfpWn8ipzOBvDv4t69GA8-kOEVH3-_j9bDXy8_dp__azT-"
            "NmHffBpN2NiZPSyCz5v1bw_mA3On__39lrc_rpffxPPNvybxJHaeev-5eP46mjji-sK5uF0_fG19_mp_"
            "Au7v3ikjSkd4nrw0S4wLj_CFvqcybrjPPh1IH0Du-_xB6RajhciuYSFNrqWCE2UmCkTVKSUkIkcxZwZd"
            "6BTsGKxUGjSacWrO-JVU8rHXTISyw-o38t85TzP3trr7TTohXv0rCYfnZ3t_y-x_AYfjkBU="
        ),
    ),
)

_EXAMPLE_ALIASES: dict[str, str] = {
    "amazon": "amazon_ice_shot",
    "amazon_ice_shot": "amazon_ice_shot",
    "ice_shot": "amazon_ice_shot",
    "spark": "stormweaver_spark",
    "stormweaver": "stormweaver_spark",
    "stormweaver_spark": "stormweaver_spark",
}


def get_example_build(example_id: str) -> ExampleBuildPreset:
    key = example_id.strip().lower().removeprefix("example:")
    canonical = _EXAMPLE_ALIASES.get(key, key)
    for preset in EXAMPLE_BUILDS:
        if preset.example_id == canonical:
            return preset
    available = ", ".join(p.example_id for p in EXAMPLE_BUILDS)
    raise ValueError(f"Unknown example build {example_id!r}. Available examples: {available}.")


def list_example_builds() -> list[dict[str, Any]]:
    return [
        {
            "example_id": p.example_id,
            "label_en": p.label_en,
            "label_zh": p.label_zh,
            "summary_en": p.summary_en,
            "summary_zh": p.summary_zh,
            "character_name": p.character_name,
            "class_name": p.class_name,
            "ascendancy_name": p.ascendancy_name,
            "level": p.level,
            "main_skill": p.main_skill,
            "default_budget_divine": p.default_budget_divine,
            "pob_code": p.pob_code,
        }
        for p in EXAMPLE_BUILDS
    ]


class SlotWeaknessEntry(Poe2Model):
    slot: str
    slot_zh: str
    equipped_name: str | None = None
    equipped_base: str | None = None
    equipped_rarity: str = "EMPTY"
    quality: int = 0
    sockets: int = 0
    explicit_mod_count: int = 0
    resistance_floors: dict[str, int] = Field(default_factory=dict)
    headroom_score: float = 0.0
    probe_dps_pct: float = 0.0
    probe_ehp_pct: float = 0.0
    weakness_tags: list[str] = Field(default_factory=list)
    summary_en: str = ""
    summary_zh: str = ""


class UpgradeRecommendation(Poe2Model):
    rank: int
    slot: str
    slot_zh: str
    upgrade_kind: UpgradeKind
    title_en: str
    title_zh: str
    current_item_en: str
    current_item_zh: str
    estimated_cost_divine: float
    estimated_cost_exalted: float | None = None
    cost_basis: CostBasis
    dps_before: float
    dps_after: float
    dps_delta: float
    dps_pct: float
    ehp_before: float
    ehp_after: float
    ehp_delta: float
    ehp_pct: float
    life_delta: float = 0.0
    es_delta: float = 0.0
    resist_deltas: dict[str, float] = Field(default_factory=dict)
    dps_per_divine: float = 0.0
    ehp_per_divine: float = 0.0
    priority_score_per_divine: float = 0.0
    key_affixes_en: list[str] = Field(default_factory=list)
    key_affixes_zh: list[str] = Field(default_factory=list)
    rationale_en: str
    rationale_zh: str
    trade_filter_hint_en: str
    trade_filter_hint_zh: str
    trade_url: str
    trade2_query: dict[str, Any] = Field(default_factory=dict)
    listing_id: str | None = None
    candidate_item_text: str | None = None


class UpgradeAuditReport(Poe2Model):
    patch: str = POE2_PATCH
    league: str = DEFAULT_LEAGUE
    priority: UpgradePriority = "balanced"
    budget_divine: float = DEFAULT_DIVINE_BUDGET
    estimated_spend_divine: float = 0.0
    divine_exalted_rate: float | None = None
    pricing_mode: PricingMode = "offline_pob2"
    offline_reason: str | None = None
    dewatered: bool = True
    character_name: str = "Exile"
    class_name: str = "Adventurer"
    class_name_zh: str = "流放者"
    ascendancy_name: str | None = None
    ascendancy_name_zh: str | None = None
    level: int = 1
    main_skill: str | None = None
    main_skill_zh: str | None = None
    raw_dps: float = 0.0
    baseline_dps: float = 0.0
    projected_dps: float = 0.0
    combined_dps_delta: float = 0.0
    combined_dps_pct: float = 0.0
    dps_inflation_pct: float = 0.0
    baseline_ehp: float = 0.0
    projected_ehp: float = 0.0
    combined_ehp_delta: float = 0.0
    combined_ehp_pct: float = 0.0
    life: float = 0.0
    energy_shield: float = 0.0
    spirit_unreserved: int = 0
    spirit_total: int = 0
    movement_speed_mod: float = 1.0
    chaos_immune: bool = False
    baseline_resists: dict[str, float] = Field(default_factory=dict)
    projected_resists: dict[str, float] = Field(default_factory=dict)
    pinnacle_ready: bool = False
    bottlenecks: list[str] = Field(default_factory=list)
    bottlenecks_zh: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    slot_weaknesses: list[SlotWeaknessEntry] = Field(default_factory=list)
    top_upgrades: list[UpgradeRecommendation] = Field(default_factory=list)


def parse_divine_budget(
    raw: float | int | str | None,
    *,
    default: float = DEFAULT_DIVINE_BUDGET,
) -> float:
    """Parse and validate a Divine Orb budget (`10`, `10.0`, `'10d'`, `'10div'`)."""
    try:
        parsed = parse_unified_budget(raw, default_unit="div")
    except ValueError as exc:
        raise ValueError(
            f"Invalid Divine budget {raw!r}. Pass a positive number in Divines "
            "(e.g. 10, 5.5, '10d', or '10div')."
        ) from exc
    if parsed is None:
        return default
    val, unit = parsed
    if unit != "div":
        raise ValueError(
            f"Invalid Divine budget {raw!r}. Pass a positive number in Divines "
            "(e.g. 10, 5.5, '10d', or '10div')."
        )
    if val < MIN_DIVINE_BUDGET or val > MAX_DIVINE_BUDGET:
        raise ValueError(
            f"Divine budget must be between {MIN_DIVINE_BUDGET:g}D and "
            f"{MAX_DIVINE_BUDGET:,.0f}D (got {val!r})."
        )
    return round(val, 2)


def normalize_upgrade_priority(raw: str | None) -> UpgradePriority:
    if raw is None:
        return "balanced"
    low = raw.strip().lower()
    if low == "balanced":
        return "balanced"
    if low in ("dps", "fulldps", "damage", "offence", "offense"):
        return "dps"
    if low in ("ehp", "totalehp", "defence", "defense", "tank"):
        return "ehp"
    raise ValueError(f"Unsupported priority {raw!r}; expected one of 'balanced', 'dps', or 'ehp'.")


def _zh_name(category: str, en_name: str | None) -> str | None:
    if not en_name:
        return None
    names = get_locale_catalog().build_names
    return names.get(category, {}).get(en_name, en_name)


def _slot_zh(slot: str) -> str:
    short_map = {
        "Weapon 1": "主手武器",
        "Weapon 2": "副手栏位",
        "Helmet": "头盔",
        "Body Armour": "胸甲",
        "Gloves": "手套",
        "Boots": "鞋子",
        "Amulet": "项链",
        "Ring 1": "左戒指",
        "Ring 2": "右戒指",
        "Belt": "腰带",
    }
    return short_map.get(slot) or _AUDIT_SLOTS.get(slot, slot)


def _localize_affix_hint(affix_en: str) -> str:
    """Translate common PoE2 affix summary lines into concise Simplified Chinese."""
    out = affix_en
    replacements = (
        ("Fire and Cold Resistances", "火焰与冰霜抗性"),
        ("Fire and Lightning Resistances", "火焰与闪电抗性"),
        ("Cold and Lightning Resistances", "冰霜与闪电抗性"),
        ("Fire and Chaos Resistances", "火焰与混沌抗性"),
        ("Cold and Chaos Resistances", "冰霜与混沌抗性"),
        ("Lightning and Chaos Resistances", "闪电与混沌抗性"),
        ("of Damage is taken from Mana before Life", "伤害优先由魔力承受"),
        ("Physical Damage to Attacks", "攻击物理伤害"),
        ("Cold Damage to Attacks", "攻击冰霜伤害"),
        ("Fire Damage to Attacks", "攻击火焰伤害"),
        ("Lightning Damage to Attacks", "攻击闪电伤害"),
        ("Elemental Damage with Attacks", "攻击元素伤害"),
        ("Damage with Bow Skills", "弓类技能伤害"),
        ("Damage with Mace Skills", "锤类技能伤害"),
        ("Damage with Quarterstaff Skills", "节杖技能伤害"),
        ("Damage with Crossbow Skills", "十字弓技能伤害"),
        ("Damage with Spear Skills", "长锋技能伤害"),
        ("Projectile Damage", "投射物伤害"),
        ("Elemental Damage", "元素伤害"),
        ("Physical Damage", "物理伤害"),
        ("Spell Damage", "法术伤害"),
        ("Lightning Damage", "闪电伤害"),
        ("Cold Damage", "冰霜伤害"),
        ("Fire Damage", "火焰伤害"),
        ("Chaos Damage", "混沌伤害"),
        ("Attack Speed", "攻击速度"),
        ("Cast Speed", "施法速度"),
        ("Movement Speed", "移动速度"),
        ("Global Critical Hit Chance", "全局暴击率"),
        ("Critical Hit Chance for Spells", "法术暴击率"),
        ("Critical Damage Bonus", "暴击伤害加成"),
        ("Critical Hit Chance", "暴击率"),
        ("to Level of all Projectile Skills", "所有投射物技能等级"),
        ("to Level of all Spell Skills", "所有法术技能等级"),
        ("to Level of all Lightning Spell Skills", "所有闪电法术技能等级"),
        ("to Level of all Cold Spell Skills", "所有冰霜法术技能等级"),
        ("to Level of all Fire Spell Skills", "所有火焰法术技能等级"),
        ("to Level of all Physical Spell Skills", "所有物理法术技能等级"),
        ("to Level of all Chaos Spell Skills", "所有混沌法术技能等级"),
        ("to Level of all Melee Skills", "所有近战技能等级"),
        ("to Level of all Minion Skills", "所有召唤物技能等级"),
        ("to maximum Life", "最大生命"),
        ("to maximum Energy Shield", "最大能量护盾"),
        ("to maximum Mana", "最大魔力"),
        ("increased Energy Shield", "能量护盾提高"),
        ("increased Evasion Rating", "闪避值提高"),
        ("increased Armour", "护甲提高"),
        ("Mana Regeneration Rate", "魔力回复速度"),
        ("Life Regeneration Rate", "生命回复速度"),
        ("to all Elemental Resistances", "全部元素抗性"),
        ("to Fire Resistance", "火焰抗性"),
        ("to Cold Resistance", "冰霜抗性"),
        ("to Lightning Resistance", "闪电抗性"),
        ("to Chaos Resistance", "混沌抗性"),
        ("to Accuracy Rating", "命中值"),
        ("to Spirit", "精魂"),
        ("to all Attributes", "全属性"),
        ("to Strength", "力量"),
        ("to Dexterity", "敏捷"),
        ("to Intelligence", "智慧"),
        ("Adds ", "附加 "),
        ("increased ", "提高 "),
    )
    for src, dst in replacements:
        out = re.sub(re.escape(src), dst, out, flags=re.IGNORECASE)
    out = re.sub(r"\b(\d+)\s+to\s+(\d+)\b", r"\1-\2", out, flags=re.IGNORECASE)
    out = re.sub(r"\bto\s+", "", out, flags=re.IGNORECASE)
    return out


def _localize_topoff_action_zh(action_en: str) -> str:
    """Translate `craft_topoff` material action lines into Simplified Chinese."""
    m_qual = re.match(r"^Quality\s+(\d+)%\s*->\s*20%\s*\((\d+)x\s+(.+)\)$", action_en)
    if m_qual:
        cur_q, cnt, cur_nm = m_qual.group(1), m_qual.group(2), m_qual.group(3)
        zh_cur = (
            "磨刀石"
            if "Whetstone" in cur_nm
            else ("护甲片" if "Scrap" in cur_nm else cur_nm)
        )
        return f"品质 {cur_q}% -> 20%（{cnt}×{zh_cur}）"
    m_art = re.match(r"^\+(\d+)x\s+Artificer's Orb$", action_en)
    if m_art:
        return f"+{m_art.group(1)}×工匠石开孔"
    m_rune = re.match(r"^\+(\d+)x\s+Greater Iron Rune\s*\((.+)\)$", action_en)
    if m_rune:
        cnt, mod_en = m_rune.group(1), m_rune.group(2)
        mod_zh = (
            mod_en.replace(
                "18% increased Armour, Evasion and Energy Shield",
                "护甲/闪避/护盾提高 18%",
            )
            .replace("18% increased Physical Damage", "物理伤害提高 18%")
            .replace("30% increased Spell Damage", "法术伤害提高 30%")
        )
        return f"+{cnt}×高级钢铁符文（{mod_zh}）"
    return _localize_affix_hint(action_en)


def _localize_bottleneck_zh(code: str, text_en: str, baseline: BuildStats) -> str:
    """Render concise Simplified Chinese diagnostics for every `audit_build` bottleneck code."""
    if code == "uncapped_elemental_resistances":
        missing = [
            f"{lbl} {val:.0f}%"
            for lbl, val in (
                ("火抗", baseline.fire_resist),
                ("冰抗", baseline.cold_resist),
                ("电抗", baseline.lightning_resist),
            )
            if val < 75.0
        ]
        detail = f"（{' / '.join(missing)}）" if missing else ""
        return f"元素抗性未满 75% 上限{detail}，优先通过防具词缀或符文补齐三抗。"
    if code == "unsustainable_mana":
        return (
            f"持续施放魔力入不敷出（每秒回复 {baseline.mana_regen:.0f} vs "
            f"消耗 {baseline.mana_per_second_cost:.0f}），请补魔力回复或减耗辅助。"
        )
    if code == "support_padding":
        return "主技能含条件性爆发辅助或超负荷攻速注水，实战持续输出以去水面板为准。"
    if code == "weapon_swap_trap":
        return "副武器组切换存在属性、精魂或抗性断档风险，请核对两套武器组配置。"
    return _AUDIT_BOTTLENECK_BY_CODE.get(code, text_en)


def _parse_raw_item_metrics(raw_text: str) -> tuple[int, int, int]:
    """Return `(quality, sockets, explicit_mod_count)` from PoB2 raw item text."""
    if not raw_text.strip():
        return 0, 0, 0
    quality = 0
    sockets = 0
    implicits_left: int | None = None
    explicit_count = 0
    header_prefixes = (
        "Rarity:",
        "Unique ID:",
        "Item Level:",
        "Quality:",
        "Sockets:",
        "Rune:",
        "LevelReq:",
        "Implicits:",
        "Armour:",
        "Evasion:",
        "Energy Shield:",
        "Block:",
        "Spirit:",
        "Selected Variant:",
        "Has Alt Variant",
        "Variant:",
        "League:",
        "Source:",
        "Corrupted",
        "Mirrored",
        "Sanctified",
    )
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    for idx, ln in enumerate(lines):
        if ln.startswith("Quality:"):
            m = re.search(r"\d+", ln)
            if m:
                quality = int(m.group(0))
        elif ln.startswith("Sockets:"):
            sockets = ln.split(":", 1)[1].count("S")
        elif ln.startswith("Implicits:"):
            m = re.search(r"\d+", ln)
            implicits_left = int(m.group(0)) if m else 0
            continue
        if implicits_left is not None:
            if ln.startswith(("{rune}", "{enchant}")):
                continue
            if implicits_left > 0:
                implicits_left -= 1
                continue
            if not ln.startswith(header_prefixes):
                explicit_count += 1
        elif idx >= 3 and not ln.startswith(header_prefixes) and not ln.startswith("{"):
            explicit_count += 1
    return quality, sockets, explicit_count


def _default_probe_base(slot: str, stats: BuildStats, items_by_slot: Mapping[str, Any]) -> str:
    cur = items_by_slot.get(slot)
    if isinstance(cur, Mapping):
        rarity = str(cur.get("rarity") or "").upper()
        base = str(cur.get("baseName") or "").strip()
        if base and not (rarity == "UNIQUE" and slot in ("Ring 1", "Ring 2", "Amulet", "Belt")):
            return base
    is_es = stats.energy_shield >= stats.life * 0.6
    if slot == "Weapon 1":
        return "Attuned Wand" if is_es else "Warmonger Bow"
    if slot == "Weapon 2":
        w1 = items_by_slot.get("Weapon 1") or {}
        w1_base = str(w1.get("baseName") or "").lower()
        if "bow" in w1_base:
            return "Primed Quiver"
        return "Hallowed Focus"
    if slot == "Helmet":
        return "Twig Circlet" if is_es else "Freebooter Cap"
    if slot == "Body Armour":
        return "Hexer's Robe" if is_es else "Wayfarer Jacket"
    if slot == "Gloves":
        return "Torn Gloves" if is_es else "Firm Bracers"
    if slot == "Boots":
        return "Straw Sandals" if is_es else "Laced Boots"
    if slot == "Amulet":
        return "Solar Amulet"
    if slot in ("Ring 1", "Ring 2"):
        return (
            "Amethyst Ring" if stats.chaos_resist < 45 and not stats.chaos_immune else "Gold Ring"
        )
    return "Heavy Belt"


def _can_audit_offhand(items_by_slot: Mapping[str, Any]) -> bool:
    if "Weapon 2" in items_by_slot:
        return True
    w1 = items_by_slot.get("Weapon 1")
    if not isinstance(w1, Mapping):
        return True
    w1_base = str(w1.get("baseName") or "").lower()
    if "bow" in w1_base and "crossbow" not in w1_base:
        return True
    return not any(tok in w1_base for tok in _NON_OFFHAND_2H_KEYWORDS)


def _build_fast_slot_probe_text(
    slot: str,
    base_name: str,
    stats: BuildStats,
    floors: Mapping[str, int],
) -> str:
    """Construct an archetype-aware benchmark Rare item to measure PoB2 slot headroom in <2ms."""
    low_base = base_name.lower()
    is_es = stats.energy_shield >= max(400.0, stats.life * 0.6)
    lines = ["Rarity: RARE", f"Audit Probe {slot}", base_name, "Implicits: 0"]

    if slot == "Weapon 1":
        if (
            any(k in low_base for k in ("wand", "staff", "sceptre"))
            and "quarterstaff" not in low_base
        ):
            lines.extend(
                [
                    "95% increased Spell Damage",
                    "+3 to Level of all Spell Skills",
                    "24% increased Cast Speed",
                    "+110 to maximum Mana",
                ]
            )
        else:
            lines.extend(
                [
                    "135% increased Physical Damage",
                    "Adds 32 to 58 Physical Damage",
                    "Adds 28 to 52 Cold Damage",
                    "18% increased Attack Speed",
                ]
            )
    elif slot == "Weapon 2":
        if "quiver" in low_base:
            lines.extend(
                [
                    "Adds 14 to 26 Physical Damage to Attacks",
                    "Adds 16 to 30 Cold Damage to Attacks",
                    "16% increased Attack Speed",
                    "+90 to maximum Life",
                ]
            )
        else:
            lines.extend(
                [
                    "65% increased Spell Damage",
                    "85% increased Energy Shield",
                    "+85 to maximum Energy Shield",
                    "18% increased Cast Speed",
                ]
            )
    elif slot == "Amulet":
        lines.extend(
            [
                "+2 to Level of all Projectile Skills"
                if not is_es
                else "+2 to Level of all Spell Skills",
                "+95 to maximum Energy Shield" if is_es else "+110 to maximum Life",
                "+30 to Spirit",
                "+30 to Strength",
                "+30 to Dexterity",
                "+30 to Intelligence",
            ]
        )
    elif slot in ("Ring 1", "Ring 2"):
        if is_es:
            lines.extend(
                [
                    "28% increased Lightning Damage",
                    "12% increased Cast Speed",
                    "+110 to maximum Mana",
                ]
            )
        else:
            lines.extend(
                [
                    "Adds 12 to 22 Cold Damage to Attacks",
                    "Adds 10 to 18 Physical Damage to Attacks",
                    "+105 to maximum Life",
                ]
            )
    elif slot == "Boots":
        lines.extend(
            [
                "35% increased Movement Speed",
                "85% increased Energy Shield" if is_es else "85% increased Evasion Rating",
                "+85 to maximum Energy Shield" if is_es else "+115 to maximum Life",
            ]
        )
    elif slot == "Gloves":
        if is_es:
            lines.extend(
                [
                    "85% increased Energy Shield",
                    "+85 to maximum Energy Shield",
                    "+85 to maximum Mana",
                ]
            )
        else:
            lines.extend(
                [
                    "Adds 12 to 22 Cold Damage to Attacks",
                    "16% increased Attack Speed",
                    "+110 to maximum Life",
                ]
            )
    else:
        lines.extend(
            [
                "95% increased Energy Shield" if is_es else "95% increased Evasion Rating",
                "+115 to maximum Energy Shield" if is_es else "+130 to maximum Life",
            ]
        )

    if slot != "Weapon 1":
        for elem, cap_stat in (
            ("fire", stats.fire_resist),
            ("cold", stats.cold_resist),
            ("lightning", stats.lightning_resist),
        ):
            need = max(int(floors.get(elem, 0)), int(max(0.0, 75.0 - cap_stat)))
            if need > 0:
                lines.append(f"+{min(42, max(24, need))}% to {elem.capitalize()} Resistance")
        if not stats.chaos_immune and (floors.get("chaos", 0) > 0 or stats.chaos_resist < 55.0):
            lines.append("+25% to Chaos Resistance")

    raw = "\n".join(lines)
    topped, _, _ = _synthesize_topoff_pob_item_text(
        raw, equipment_slot=slot, base_type=base_name, corrupted=False
    )
    return topped


def _priority_gain_score(
    diff: ItemUpgradeDiff,
    baseline: BuildStats,
    priority: UpgradePriority,
) -> float:
    dps_pct = (
        diff.full_dps_pct
        if baseline.effective_dps > 0
        else (diff.full_dps_delta / 50.0 if diff.full_dps_delta > 0 else 0.0)
    )
    ehp_pct = diff.total_ehp_pct

    # Reward fixing uncapped elemental resistances or dangerous low Chaos resist
    res_bonus = 0.0
    for elem, cur_val in (
        ("fire", baseline.fire_resist),
        ("cold", baseline.cold_resist),
        ("lightning", baseline.lightning_resist),
    ):
        delta_r = float(diff.resist_deltas.get(elem, 0.0))
        if cur_val < 75.0 and delta_r > 0:
            res_bonus += min(75.0 - cur_val, delta_r) * 0.35
    if not baseline.chaos_immune and baseline.chaos_resist < 50.0:
        delta_ch = float(diff.resist_deltas.get("chaos", 0.0))
        if delta_ch > 0:
            res_bonus += min(50.0 - baseline.chaos_resist, delta_ch) * 0.25

    if priority == "dps":
        if dps_pct <= 0.1 and res_bonus <= 0:
            return 0.0
        return max(0.0, 1.0 * dps_pct + 0.15 * max(-5.0, ehp_pct) + 0.10 * res_bonus)
    if priority == "ehp":
        if ehp_pct <= 0.1 and res_bonus <= 0:
            return 0.0
        return max(0.0, 1.0 * ehp_pct + 0.15 * max(-5.0, dps_pct) + 0.45 * res_bonus)
    if dps_pct <= 0.1 and ehp_pct <= 0.1 and res_bonus <= 0:
        return 0.0
    return max(0.0, 0.65 * dps_pct + 0.50 * ehp_pct + 0.30 * res_bonus)


def _is_safe_upgrade(
    diff: ItemUpgradeDiff,
    baseline: BuildStats,
    warnings: Sequence[str],
    priority: UpgradePriority,
) -> bool:
    after_spirit = baseline.spirit_unreserved + diff.spirit_unreserved_delta
    if after_spirit < min(0, baseline.spirit_unreserved):
        return False
    for w in warnings:
        low = w.lower()
        if "unmet " in low and baseline.attributes_met:
            return False
    if priority != "ehp" and baseline.effective_dps > 0 and diff.full_dps_pct < -3.0:
        return False
    if priority != "dps" and baseline.total_ehp > 0 and diff.total_ehp_pct < -5.0:
        return False
    for elem, cur_val in (
        ("fire", baseline.fire_resist),
        ("cold", baseline.cold_resist),
        ("lightning", baseline.lightning_resist),
    ):
        after_r = cur_val + float(diff.resist_deltas.get(elem, 0.0))
        if cur_val >= 75.0 and after_r < 73.0:
            return False
    return True


def _instantiate_stat_weight_line(stat: StatWeightEntry, roll_fraction: float) -> str | None:
    """Turn a PoB2 TradeQueryGenerator stat entry into a clean PoB2 Item.lua explicit line."""
    if not stat.stat_id.startswith("explicit."):
        return None
    if stat.roll_min is None or stat.roll_max is None or stat.roll_max <= 0:
        return None
    label = _LOCAL_SUFFIX_RE.sub("", stat.stat_label.strip())
    if not label or "Allocates " in label or "\n" in label:
        return None
    low = label.lower()
    if any(
        skip in low
        for skip in (
            "socketed",
            "presence",
            "light radius",
            "stun threshold",
            "thorns",
            "flask",
            "charm",
        )
    ):
        return None

    target_val = stat.roll_min + (stat.roll_max - stat.roll_min) * max(
        0.25, min(0.92, roll_fraction)
    )
    hash_count = label.count("#")
    if hash_count == 0:
        return None
    if hash_count == 2 and "adds # to #" in low:
        lo_v = max(1, int(round(target_val * 0.70)))
        hi_v = max(lo_v + 1, int(round(target_val * 1.30)))
        line = label.replace("#", str(lo_v), 1).replace("#", str(hi_v), 1)
        return line
    if hash_count == 1:
        is_level = "to level of all" in low
        val_int = (
            max(1, min(int(round(stat.roll_max)), int(round(target_val))))
            if is_level
            else max(1, int(round(target_val)))
        )
        if label.startswith("# to ") or label.startswith("#% to "):
            return "+" + label.replace("#", str(val_int), 1)
        return label.replace("#", str(val_int), 1)
    return None


def _synthesize_weighted_rare_candidate(
    slot: str,
    base_name: str,
    weights: SlotStatWeights,
    baseline: BuildStats,
    floors: Mapping[str, int],
    slot_budget_divine: float,
) -> tuple[str, list[str]]:
    """Synthesize a realistic PoE2 0.5.5 Rare item calibrated to `slot_budget_divine`."""
    if slot_budget_divine <= 1.5:
        roll_frac = 0.52
        max_weighted_affixes = 2
    elif slot_budget_divine <= 6.0:
        roll_frac = 0.68
        max_weighted_affixes = 3
    elif slot_budget_divine <= 20.0:
        roll_frac = 0.78
        max_weighted_affixes = 3
    else:
        roll_frac = 0.88
        max_weighted_affixes = 4

    affixes: list[str] = []
    seen_families: set[str] = set()

    for entry in weights.weights:
        if entry.weight <= 0:
            continue
        line = _instantiate_stat_weight_line(entry, roll_frac)
        if not line:
            continue
        # Deduplicate overlapping affix families (e.g. multiple +Level or duplicate Life)
        fam_key = re.sub(r"[+\-\d%]+", "#", line.lower())
        if "to level of all" in fam_key:
            fam_key = "skill_level"
        if fam_key in seen_families:
            continue
        seen_families.add(fam_key)
        affixes.append(line)
        if len(affixes) >= max_weighted_affixes:
            break

    # Ensure defensive / resistance preservation on non-weapon slots
    is_es = baseline.energy_shield >= max(400.0, baseline.life * 0.6)
    if slot != "Weapon 1":
        has_pool = any("maximum life" in a.lower() or "energy shield" in a.lower() for a in affixes)
        if not has_pool and len(affixes) < 5:
            pool_val = int(round((85 if is_es else 105) * roll_frac / 0.72))
            affixes.append(
                f"+{pool_val} to maximum Energy Shield" if is_es else f"+{pool_val} to maximum Life"
            )
        if slot == "Boots" and not any("movement speed" in a.lower() for a in affixes):
            ms_val = 35 if slot_budget_divine >= 5.0 else 30
            affixes.insert(0, f"{ms_val}% increased Movement Speed")

        res_added = 0
        for elem, cur_val in (
            ("fire", baseline.fire_resist),
            ("cold", baseline.cold_resist),
            ("lightning", baseline.lightning_resist),
        ):
            if res_added >= 2 or len(affixes) >= 6:
                break
            already = any(f"{elem} resistance" in a.lower() for a in affixes)
            need = max(int(floors.get(elem, 0)), int(max(0.0, 75.0 - cur_val)))
            if need > 0 and not already:
                amt = min(42, max(24, need))
                affixes.append(f"+{amt}% to {elem.capitalize()} Resistance")
                res_added += 1

        if (
            res_added < 2
            and len(affixes) < 6
            and not baseline.chaos_immune
            and (floors.get("chaos", 0) > 0 or baseline.chaos_resist < 50.0)
            and not any("chaos resistance" in a.lower() for a in affixes)
        ):
            ch_amt = min(29, max(19, int(floors.get("chaos", 23))))
            affixes.append(f"+{ch_amt}% to Chaos Resistance")

    if not affixes:
        fallback_txt = _build_fast_slot_probe_text(slot, base_name, baseline, floors)
        parsed_affixes = [
            ln
            for ln in fallback_txt.splitlines()[4:]
            if ln and not ln.startswith(("Quality:", "Sockets:", "Rune:", "Implicits:"))
        ]
        return fallback_txt, parsed_affixes[:4]

    raw_text = "\n".join(
        [
            "Rarity: RARE",
            f"Target {slot} ({slot_budget_divine:g}D)",
            base_name,
            "Implicits: 0",
            *affixes[:6],
        ]
    )
    topped, top_notes, _ = _synthesize_topoff_pob_item_text(
        raw_text, equipment_slot=slot, base_type=base_name, corrupted=False
    )
    return topped, affixes[:4]


def _decorate_trade2_query_with_budget(
    raw_filter: Mapping[str, Any],
    *,
    slot_budget_divine: float,
    divine_exalted: float | None,
    character_level: int,
) -> dict[str, Any]:
    payload = (
        copy.deepcopy(dict(raw_filter))
        if raw_filter
        else {
            "query": {"status": {"option": "securable"}, "filters": {}, "stats": []},
            "sort": {"price": "asc"},
        }
    )
    q = payload.setdefault("query", {})
    filters = q.setdefault("filters", {})
    req_f = filters.setdefault("req_filters", {"filters": {}})
    req_f.setdefault("filters", {})["lvl"] = {"max": character_level}
    trade_f = filters.setdefault("trade_filters", {"filters": {}})
    if divine_exalted is not None and divine_exalted > 0:
        trade_f.setdefault("filters", {})["price"] = {
            "max": max(1, int(round(slot_budget_divine * divine_exalted)))
        }
    else:
        trade_f.setdefault("filters", {})["price"] = {
            "option": "divine",
            "max": round(slot_budget_divine, 1),
        }
    return payload


def _build_prefilled_trade_url(league: str, trade2_query: Mapping[str, Any]) -> str:
    if get_game_realm() == GameRealm.CN:
        return CN_MARKET_URL
    enc_league = url_quote(league, safe="")
    compact_q = json.dumps(trade2_query, separators=(",", ":"), ensure_ascii=True)
    if len(compact_q) <= 1800:
        return (
            f"{GGG_TRADE2_WEB_BASE_URL.rstrip('/')}/{enc_league}?q={url_quote(compact_q, safe='')}"
        )
    return f"{GGG_TRADE2_WEB_BASE_URL.rstrip('/')}/{enc_league}"


def _format_trade_filter_hints(
    slot: str,
    base_name: str,
    key_affixes_en: Sequence[str],
    key_affixes_zh: Sequence[str],
    cost_divine: float,
    upgrade_kind: UpgradeKind,
) -> tuple[str, str]:
    base_zh = _zh_name("base_item", base_name) or _slot_zh(slot)
    if upgrade_kind == "craft_topoff":
        en = (
            f"Bench-free 0.5.5 Top-Off on equipped {base_name}: "
            f"20% Quality + Artificer's Orb + Greater Runes (~{cost_divine:g}D)"
        )
        zh = (
            f"直接打满当前 {base_zh}：补满 20% 品质 + 工匠石开孔 + "
            f"高级符文/魂核（约 {cost_divine:g}D）"
        )
        return en, zh

    short_en = ", ".join(key_affixes_en[:3]) if key_affixes_en else "High PoB2 weighted affixes"
    short_zh = "、".join(key_affixes_zh[:3]) if key_affixes_zh else "高权重有效词缀"
    min_cnt = min(2, max(1, len(key_affixes_en[:3]) - 1))
    en = (
        f"{slot} ({base_name}) · Count >= {min_cnt} [{short_en}] · "
        f"Instant Buyout <= {cost_divine:g}D"
    )
    zh = (
        f"{_slot_zh(slot)}（{base_zh}）· 至少匹配 {min_cnt} 条 [{short_zh}] · "
        f"秒买一口价 <= {cost_divine:g}D"
    )
    return en, zh


def _allocate_slot_budgets(total_budget_divine: float, count: int) -> list[float]:
    if count <= 0:
        return []
    if count == 1:
        return [round(total_budget_divine * 0.85, 2)]
    if count == 2:
        b1 = round(total_budget_divine * 0.55, 2)
        b2 = round(min(total_budget_divine - b1, total_budget_divine * 0.38), 2)
        return [max(0.1, b1), max(0.1, b2)]
    shares = (0.45, 0.30, 0.20, 0.15)
    raw = [max(0.1, round(total_budget_divine * s, 2)) for s in shares[:count]]
    # Ensure top-3 sum never exceeds total_budget_divine
    top3_sum = sum(raw[:3])
    if top3_sum > total_budget_divine:
        scale = total_budget_divine / top3_sum
        raw[:3] = [max(0.05, round(v * scale, 2)) for v in raw[:3]]
        drift = round(sum(raw[:3]) - total_budget_divine, 2)
        if drift > 0 and raw[0] > drift + 0.05:
            raw[0] = round(raw[0] - drift, 2)
    return raw


def _infer_character_name(
    raw_source_text: str | None,
    character_meta: Mapping[str, Any],
    ascendancy_name: str | None,
    class_name: str,
) -> str:
    explicit_name = str(character_meta.get("name") or "").strip()
    if explicit_name and not explicit_name.startswith("__audit"):
        return explicit_name
    if raw_source_text and raw_source_text.lstrip().startswith("<"):
        try:
            root = ET.fromstring(raw_source_text)
            build_el = root.find("Build")
            if build_el is not None:
                char_attr = (
                    build_el.attrib.get("characterName") or build_el.attrib.get("buildName") or ""
                ).strip()
                if char_attr:
                    return char_attr
        except ET.ParseError:
            pass
    return ascendancy_name or class_name or "Exile"


def _load_source_into_scratch(
    svc: BuildService,
    source: str | Path | None,
    *,
    scratch_slot: str,
    fallback_slot: str = "main",
    character_name: str | None = None,
    allow_file_paths: bool = True,
    allow_remote_urls: bool = True,
) -> tuple[str | None, str | None]:
    """Load `source` safely into `scratch_slot`, returning `(raw_xml_or_none, preset_char_name)`."""
    if source is None:
        svc.clone_slot(fallback_slot, scratch_slot, activate=False)
        return None, character_name

    if isinstance(source, Path):
        if not allow_file_paths:
            raise ValueError("Filesystem paths are disabled for web audit requests.")
        if not source.is_file():
            raise FileNotFoundError(f"Build file not found: {source}")
        raw_str = source.read_text(encoding="utf-8").strip()
        inferred_name = character_name or source.stem
    else:
        raw_str = str(source).strip()
        inferred_name = character_name

    if not raw_str:
        raise ValueError("PoB2 share code or XML cannot be empty.")

    low = raw_str.lower()
    if low.startswith("example:") or low in _EXAMPLE_ALIASES:
        preset = get_example_build(raw_str)
        raw_str = preset.pob_code
        inferred_name = character_name or preset.character_name
    elif inferred_name is None:
        for preset in EXAMPLE_BUILDS:
            if raw_str == preset.pob_code:
                inferred_name = preset.character_name
                break

    if _XML_XXE_RE.search(raw_str):
        raise ValueError("XML DOCTYPE/ENTITY declarations are rejected for security.")

    if low.startswith(("http://", "https://")):
        if not allow_remote_urls:
            raise ValueError(
                "Direct URLs are disabled on this endpoint; "
                "paste your PoB2 eN... share code or XML."
            )
        svc.load_build(raw_str, slot=scratch_slot, name=inferred_name)
        return None, inferred_name

    if allow_file_paths and "\n" not in raw_str and len(raw_str) < 400:
        cand_path = Path(raw_str).expanduser()
        if cand_path.is_file():
            file_txt = cand_path.read_text(encoding="utf-8").strip()
            if _XML_XXE_RE.search(file_txt):
                raise ValueError("XML DOCTYPE/ENTITY declarations are rejected for security.")
            raw_str = file_txt
            inferred_name = inferred_name or cand_path.stem

    if raw_str.startswith("{"):
        svc.bridge.call("load_ggg_build", {"slot": scratch_slot, "json": raw_str})
        return None, inferred_name

    xml = normalize_export_item_modifiers(decode_pob2_code_to_xml(raw_str))
    if _XML_XXE_RE.search(xml):
        raise ValueError("XML DOCTYPE/ENTITY declarations are rejected for security.")
    svc.bridge.call(
        "load_build_xml",
        {"slot": scratch_slot, "xml": xml, "name": inferred_name},
    )
    return xml, inferred_name


def audit_build_upgrades(
    source: str | Path | None = None,
    *,
    budget_divine: float | int | str = DEFAULT_DIVINE_BUDGET,
    league: str = DEFAULT_LEAGUE,
    priority: str = "balanced",
    slot: str = "main",
    character_name: str | None = None,
    dewater: bool = True,
    live_trade: bool = True,
    top_k: int = 3,
    allow_file_paths: bool = True,
    allow_remote_urls: bool = True,
    service: BuildService | None = None,
    pob_lock: Any = None,
) -> UpgradeAuditReport:
    """Evaluate a PoB2 build and compute the ranked Top-K DPS/EHP-per-Divine upgrades."""
    resolved_budget = parse_divine_budget(budget_divine)
    resolved_priority = normalize_upgrade_priority(priority)
    resolved_league = normalize_league_name(league)
    limit_k = max(1, min(5, int(top_k)))
    pob_metric: Literal["FullDPS", "TotalEHP", "balanced"] = (
        "FullDPS"
        if resolved_priority == "dps"
        else ("TotalEHP" if resolved_priority == "ehp" else "balanced")
    )

    owns_svc = service is None
    svc = service if service is not None else BuildService()
    lock_ctx = pob_lock if pob_lock is not None else nullcontext()
    scratch = f"__audit_{uuid.uuid4().hex[:8]}"
    prev_active: str | None = None
    try:
        with lock_ctx:
            try:
                cur_slot = svc.list_slots().get("activeSlot")
                if cur_slot and not str(cur_slot).startswith("__audit_"):
                    prev_active = str(cur_slot)
            except Exception:
                prev_active = None

            decoded_xml, preset_name = _load_source_into_scratch(
                svc,
                source,
                scratch_slot=scratch,
                fallback_slot=slot,
                character_name=character_name,
                allow_file_paths=allow_file_paths,
                allow_remote_urls=allow_remote_urls,
            )

            audit = svc.audit_build(slot=scratch, apply_dewater=dewater)
            insp = svc.inspect_build(slot=scratch, include_item_raw=True)
            baseline: BuildStats = insp["stats"]
            raw_stats: BuildStats = audit.raw_stats

            char_label = (
                character_name
                or preset_name
                or _infer_character_name(
                    decoded_xml,
                    insp.get("character") or {},
                    baseline.ascendancy_name,
                    baseline.class_name or "Adventurer",
                )
            )
            cls_en = baseline.class_name or "Adventurer"
            asc_en = baseline.ascendancy_name
            skill_en = baseline.main_skill

            bottlenecks_zh = [
                _localize_bottleneck_zh(code, text, baseline)
                for code, text in zip(audit.bottleneck_codes, audit.bottlenecks, strict=False)
            ]

            # 1. Inspect equipped items & run <15ms batch probe across all core slots
            items_by_slot: dict[str, Mapping[str, Any]] = {
                str(it["slot"]): it
                for it in (insp.get("items") or [])
                if isinstance(it, Mapping) and it.get("slot")
            }
            eligible_slots = [
                s
                for s in CORE_AUDIT_SLOTS
                if (s != "Weapon 2" or _can_audit_offhand(items_by_slot))
            ]

            floors_by_slot: dict[str, dict[str, int]] = {}
            probe_batch: list[dict[str, Any]] = []
            topoff_raw_by_slot: dict[str, tuple[str, list[str], str]] = {}

            for eq_slot in eligible_slots:
                try:
                    floors = svc.slot_resistance_floors(eq_slot, build_slot=scratch)
                except Pob2BridgeError:
                    floors = {}
                floors_by_slot[eq_slot] = floors
                base_nm = _default_probe_base(eq_slot, baseline, items_by_slot)
                probe_txt = _build_fast_slot_probe_text(eq_slot, base_nm, baseline, floors)
                probe_batch.append(
                    {
                        "id": f"probe::{eq_slot}",
                        "label": f"Probe {eq_slot}",
                        "targetSlot": eq_slot,
                        "itemText": probe_txt,
                    }
                )
                cur_it = items_by_slot.get(eq_slot)
                if isinstance(cur_it, Mapping) and cur_it.get("raw"):
                    raw_txt = str(cur_it["raw"])
                    is_corr = bool(cur_it.get("corrupted")) or any(
                        ln.strip().lower() == "corrupted" for ln in raw_txt.splitlines()
                    )
                    top_txt, applied, mats = _synthesize_topoff_pob_item_text(
                        raw_txt,
                        equipment_slot=eq_slot,
                        base_type=base_nm,
                        corrupted=is_corr,
                    )
                    if mats and applied:
                        topoff_raw_by_slot[eq_slot] = (top_txt, applied, base_nm)
                        probe_batch.append(
                            {
                                "id": f"topoff::{eq_slot}",
                                "label": f"{cur_it.get('name') or base_nm} (20% Qual + Runes)",
                                "targetSlot": eq_slot,
                                "itemText": top_txt,
                            }
                        )

            batch_resp = (
                svc.bridge.call("diff_items_batch", {"slot": scratch, "items": probe_batch})
                if probe_batch
                else {"results": []}
            )
        probe_results: dict[str, Mapping[str, Any]] = {
            str(r["id"]): r
            for r in (batch_resp.get("results") or [])
            if isinstance(r, Mapping) and r.get("ok") and r.get("id")
        }

        raw_slot_scores: list[tuple[float, str, SlotWeaknessEntry]] = []
        for eq_slot in eligible_slots:
            cur_it = items_by_slot.get(eq_slot)
            rarity = str(cur_it.get("rarity") or "EMPTY").upper() if cur_it else "EMPTY"
            eq_name = str(cur_it.get("name") or "").strip() or None if cur_it else None
            eq_base = str(cur_it.get("baseName") or "").strip() or None if cur_it else None
            qual, socks, mod_cnt = (
                _parse_raw_item_metrics(str(cur_it.get("raw") or "")) if cur_it else (0, 0, 0)
            )

            p_res = probe_results.get(f"probe::{eq_slot}")
            p_diff = _to_item_upgrade_diff(p_res) if p_res else None
            p_warns = [str(w) for w in (p_res.get("warnings") or [])] if p_res else []
            safe_probe = p_diff is not None and _is_safe_upgrade(
                p_diff, baseline, p_warns, resolved_priority
            )
            raw_score = (
                _priority_gain_score(p_diff, baseline, resolved_priority)
                if (p_diff is not None and safe_probe)
                else 0.0
            )

            tags: list[str] = []
            if rarity == "EMPTY":
                tags.append("empty_slot")
                raw_score += 25.0
            elif rarity in ("NORMAL", "MAGIC"):
                tags.append("low_rarity")
                raw_score += 12.0
            elif rarity == "RARE" and mod_cnt <= 3:
                tags.append("open_affixes")
                raw_score += 4.0
            if eq_slot in topoff_raw_by_slot:
                tags.append("missing_quality_or_runes")
                raw_score += 2.0
            if rarity == "UNIQUE" and raw_score <= 0.5:
                tags.append("build_enabling_unique")

            dps_pct_probe = round(p_diff.full_dps_pct, 1) if (p_diff and safe_probe) else 0.0
            ehp_pct_probe = round(p_diff.total_ehp_pct, 1) if (p_diff and safe_probe) else 0.0

            if "build_enabling_unique" in tags:
                sum_en = f"{eq_name or eq_base}: build-defining Unique preserved"
                sum_zh = (
                    f"{_zh_name('unique', eq_name) or eq_name or eq_base}：核心传奇装备，予以保留"
                )
            elif raw_score > 0:
                sum_en = (
                    f"{eq_name or eq_base or 'Empty'}: up to {dps_pct_probe:+.1f}% DPS / "
                    f"{ehp_pct_probe:+.1f}% EHP headroom"
                )
                sum_zh = (
                    f"{eq_name or eq_base or '空栏位'}：预估可挖掘 {dps_pct_probe:+.1f}% 伤害 / "
                    f"{ehp_pct_probe:+.1f}% 有效生命空间"
                )
            else:
                sum_en = f"{eq_name or eq_base or 'Equipped'}: solid roll for current budget"
                sum_zh = f"{eq_name or eq_base or '当前装备'}：当前预算下词缀扎实"

            entry = SlotWeaknessEntry(
                slot=eq_slot,
                slot_zh=_slot_zh(eq_slot),
                equipped_name=eq_name,
                equipped_base=eq_base,
                equipped_rarity=rarity,
                quality=qual,
                sockets=socks,
                explicit_mod_count=mod_cnt,
                resistance_floors=floors_by_slot[eq_slot],
                headroom_score=round(raw_score, 2),
                probe_dps_pct=dps_pct_probe,
                probe_ehp_pct=ehp_pct_probe,
                weakness_tags=tags,
                summary_en=sum_en,
                summary_zh=sum_zh,
            )
            raw_slot_scores.append((raw_score, eq_slot, entry))

        # Normalize headroom_score to 0..100 for clean visual telemetry bars
        max_raw = max((r[0] for r in raw_slot_scores), default=0.0)
        if max_raw > 0:
            for _, _, entry in raw_slot_scores:
                entry.headroom_score = round(
                    min(100.0, (entry.headroom_score / max_raw) * 100.0), 1
                )
        raw_slot_scores.sort(key=lambda row: (-row[0], CORE_AUDIT_SLOTS.index(row[1])))
        slot_weaknesses = [row[2] for row in raw_slot_scores]

        finalist_slots = [
            row[1] for row in raw_slot_scores if row[0] > 0 or row[1] in topoff_raw_by_slot
        ][: max(limit_k + 1, 4)]

        # 2. Resolve live Economy Divine rate (if requested & reachable; never fabricate fallback!)
        pricing_mode: PricingMode = "offline_pob2"
        offline_reason: str | None = None
        divine_exalted: float | None = None

        if not live_trade:
            offline_reason = "offline_mode_requested"
        elif get_game_realm() == GameRealm.CN:
            offline_reason = "cn_realm_local_pob2_mode"
        else:
            try:
                rates = svc._economy_service.get_reference_rates(resolved_league)
                if rates.divine_exalted and rates.divine_exalted > 0:
                    divine_exalted = round(float(rates.divine_exalted), 2)
                    pricing_mode = "live_trade2"
                else:
                    offline_reason = "divine_rate_unavailable"
            except (httpx.HTTPError, OSError, ValueError, BrowserVerificationRequired) as exc:
                offline_reason = f"economy_unavailable:{type(exc).__name__}"

        slot_budgets = _allocate_slot_budgets(resolved_budget, len(finalist_slots))
        candidate_pool: list[UpgradeRecommendation] = []

        for idx, eq_slot in enumerate(finalist_slots):
            slot_cap_div = slot_budgets[idx]
            cur_it = items_by_slot.get(eq_slot)
            cur_base = _default_probe_base(eq_slot, baseline, items_by_slot)
            cur_base_zh = _zh_name("base_item", cur_base) or cur_base
            if cur_it:
                raw_nm = str(cur_it.get("name") or "").strip()
                raw_bn = str(cur_it.get("baseName") or "").strip()
                cur_en = raw_nm or raw_bn or eq_slot
                short_nm = (
                    raw_nm[: -(len(raw_bn) + 2)].strip()
                    if raw_nm and raw_bn and raw_nm.endswith(f", {raw_bn}")
                    else raw_nm
                )
                cur_zh = f"{short_nm}（{cur_base_zh}）" if short_nm else cur_base_zh
            else:
                cur_en = "Empty Slot"
                cur_zh = "空栏位"

            # 2a. Try Live Trade2 discovery when online
            live_built: UpgradeRecommendation | None = None
            if pricing_mode == "live_trade2" and divine_exalted is not None:
                try:
                    max_ex = max(1.0, round(slot_cap_div * divine_exalted, 1))
                    live_kwargs: dict[str, Any] = {
                        "build_slot": scratch,
                        "metric": pob_metric,
                        "league": resolved_league,
                        "max_price_exalted": max_ex,
                        "securable_only": True,
                        "candidate_limit": 8,
                        "sort_by_value": True,
                        "normalize_craft_topoff": True,
                    }
                    if pob_lock is not None:
                        live_kwargs["pob_lock"] = pob_lock
                    live_rep = svc.find_live_slot_upgrades(eq_slot, **live_kwargs)
                    best_live: tuple[float, LiveUpgradeCandidate] | None = None
                    for cand in live_rep.candidates:
                        if not _is_safe_upgrade(
                            cand.upgrade_diff, baseline, cand.warnings, resolved_priority
                        ):
                            continue
                        gain_sc = _priority_gain_score(
                            cand.upgrade_diff, baseline, resolved_priority
                        )
                        if gain_sc <= 0:
                            continue
                        cost_ex = float(
                            cand.effective_total_cost_exalted or cand.listing.price_exalted
                        )
                        cost_div = max(0.05, round(cost_ex / divine_exalted, 2))
                        roi = gain_sc / max(0.15, cost_div)
                        if best_live is None or roi > best_live[0]:
                            best_live = (roi, cand)

                    if best_live is not None:
                        roi_val, win = best_live
                        cost_ex = round(
                            float(win.effective_total_cost_exalted or win.listing.price_exalted), 2
                        )
                        cost_div = max(0.05, round(cost_ex / divine_exalted, 2))
                        d = win.upgrade_diff
                        aff_en = list(win.listing.mod_lines[:3])
                        aff_zh = [_localize_affix_hint(a) for a in aff_en]
                        hint_en, hint_zh = _format_trade_filter_hints(
                            eq_slot,
                            win.listing.base_type,
                            aff_en,
                            aff_zh,
                            slot_cap_div,
                            "live_listing",
                        )
                        topoff_note_en = (
                            f" Includes {', '.join(win.top_off_applied)}."
                            if win.top_off_applied
                            else ""
                        )
                        topoff_note_zh = (
                            "（已计入补满 20% 品质/符文成本）" if win.top_off_applied else ""
                        )
                        win_base_zh = (
                            _zh_name("base_item", win.listing.base_type) or win.listing.base_type
                        )
                        live_built = UpgradeRecommendation(
                            rank=0,
                            slot=eq_slot,
                            slot_zh=_slot_zh(eq_slot),
                            upgrade_kind="live_listing",
                            title_en=win.upgrade_diff.candidate_label
                            or f"{win.listing.base_type} Upgrade",
                            title_zh=f"{win_base_zh} 实时市集捡漏",
                            current_item_en=cur_en,
                            current_item_zh=cur_zh,
                            estimated_cost_divine=cost_div,
                            estimated_cost_exalted=cost_ex,
                            cost_basis="live_buyout",
                            dps_before=round(d.full_dps_before, 1),
                            dps_after=round(d.full_dps_after, 1),
                            dps_delta=round(d.full_dps_delta, 1),
                            dps_pct=round(d.full_dps_pct, 2),
                            ehp_before=round(d.total_ehp_before, 1),
                            ehp_after=round(d.total_ehp_after, 1),
                            ehp_delta=round(d.total_ehp_delta, 1),
                            ehp_pct=round(d.total_ehp_pct, 2),
                            life_delta=round(d.life_delta, 1),
                            es_delta=round(d.es_delta, 1),
                            resist_deltas={k: round(v, 1) for k, v in d.resist_deltas.items()},
                            dps_per_divine=round(d.full_dps_delta / cost_div, 1),
                            ehp_per_divine=round(d.total_ehp_delta / cost_div, 1),
                            priority_score_per_divine=round(roi_val, 3),
                            key_affixes_en=aff_en,
                            key_affixes_zh=aff_zh,
                            rationale_en=(
                                f"Verified Instant Buyout on {resolved_league} "
                                f"({cost_ex:g} Ex ≈ {cost_div:g}D) giving "
                                f"{d.full_dps_pct:+.1f}% DPS and "
                                f"{d.total_ehp_pct:+.1f}% EHP.{topoff_note_en}"
                            ),
                            rationale_zh=(
                                f"实测 {resolved_league} 秒买一口价挂单"
                                f"（{cost_ex:g} 崇高 ≈ {cost_div:g}D），真实提升 "
                                f"{d.full_dps_pct:+.1f}% 伤害与 "
                                f"{d.total_ehp_pct:+.1f}% 有效生命。{topoff_note_zh}"
                            ),
                            trade_filter_hint_en=hint_en,
                            trade_filter_hint_zh=hint_zh,
                            trade_url=win.trade_url,
                            trade2_query=_decorate_trade2_query_with_budget(
                                live_rep.slot_weights.trade2_weighted_filter,
                                slot_budget_divine=slot_cap_div,
                                divine_exalted=divine_exalted,
                                character_level=baseline.level,
                            ),
                            listing_id=win.listing.listing_id,
                            candidate_item_text=d.candidate_item_text,
                        )
                except (
                    httpx.HTTPError,
                    OSError,
                    ValueError,
                    Pob2BridgeError,
                    BrowserVerificationRequired,
                ) as exc:
                    pricing_mode = "offline_pob2"
                    if offline_reason is None:
                        offline_reason = f"trade_api_unavailable:{type(exc).__name__}"

            if live_built is not None:
                candidate_pool.append(live_built)
                continue

            # 2b. Deterministic Offline PoB2 Slot Upgrade Synthesis & Verification
            with lock_ctx:
                try:
                    weights = svc.compute_slot_trade_weights(
                        eq_slot,
                        build_slot=scratch,
                        metric=pob_metric,
                        league=resolved_league,
                        securable_only=True,
                        top_n=18,
                    )
                except Pob2BridgeError:
                    weights = SlotStatWeights(
                        equipment_slot=eq_slot,
                        objective=pob_metric,
                        weights=[],
                        trade2_weighted_filter={},
                    )

                cand_txt, key_aff_en = _synthesize_weighted_rare_candidate(
                    eq_slot,
                    cur_base,
                    weights,
                    baseline,
                    floors_by_slot[eq_slot],
                    slot_cap_div,
                )
                eval_batch = [
                    {
                        "id": "synth_rare",
                        "label": f"Target {cur_base}",
                        "targetSlot": eq_slot,
                        "itemText": cand_txt,
                    }
                ]
                eval_resp = svc.bridge.call(
                    "diff_items_batch", {"slot": scratch, "items": eval_batch}
                )
            synth_raw = next(
                (
                    r
                    for r in (eval_resp.get("results") or [])
                    if isinstance(r, Mapping) and r.get("ok") and r.get("id") == "synth_rare"
                ),
                None,
            )

            best_offline: UpgradeRecommendation | None = None
            best_offline_roi = 0.0

            if synth_raw is not None:
                s_diff = _to_item_upgrade_diff(synth_raw, item_text=cand_txt)
                s_warns = [str(w) for w in (synth_raw.get("warnings") or [])]
                if _is_safe_upgrade(s_diff, baseline, s_warns, resolved_priority):
                    s_score = _priority_gain_score(s_diff, baseline, resolved_priority)
                    if s_score > 0:
                        s_roi = s_score / max(0.2, slot_cap_div)
                        key_aff_zh = [_localize_affix_hint(a) for a in key_aff_en]
                        t_query = _decorate_trade2_query_with_budget(
                            weights.trade2_weighted_filter,
                            slot_budget_divine=slot_cap_div,
                            divine_exalted=divine_exalted,
                            character_level=baseline.level,
                        )
                        t_url = _build_prefilled_trade_url(resolved_league, t_query)
                        hint_en, hint_zh = _format_trade_filter_hints(
                            eq_slot, cur_base, key_aff_en, key_aff_zh, slot_cap_div, "rare_upgrade"
                        )
                        res_fixes_en = [
                            f"{el.capitalize()} {dv:+.0f}%"
                            for el, dv in s_diff.resist_deltas.items()
                            if dv > 0
                            and (
                                (
                                    el in ("fire", "cold", "lightning")
                                    and getattr(baseline, f"{el}_resist") < 75
                                )
                                or (
                                    el == "chaos"
                                    and not baseline.chaos_immune
                                    and baseline.chaos_resist < 50
                                )
                            )
                        ]
                        res_clause_en = (
                            f" Also patches {', '.join(res_fixes_en)}." if res_fixes_en else ""
                        )
                        res_zh_labels = {
                            "fire": "火抗",
                            "cold": "冰抗",
                            "lightning": "电抗",
                            "chaos": "混抗",
                        }
                        res_fixes_zh = [
                            f"{res_zh_labels[el]} {dv:+.0f}%"
                            for el, dv in s_diff.resist_deltas.items()
                            if dv > 0
                            and (
                                (
                                    el in ("fire", "cold", "lightning")
                                    and getattr(baseline, f"{el}_resist") < 75
                                )
                                or (
                                    el == "chaos"
                                    and not baseline.chaos_immune
                                    and baseline.chaos_resist < 50
                                )
                            )
                        ]
                        res_clause_zh = (
                            f"同时补齐 {' / '.join(res_fixes_zh)}。" if res_fixes_zh else ""
                        )

                        max_socks, qual_cur, _ = _classify_topoff_slot_profile(eq_slot, cur_base)
                        has_topoff = max_socks > 0 or qual_cur is not None
                        rare_title_en = (
                            f"20% Qual + Runed Rare {cur_base}"
                            if has_topoff
                            else f"High-Roll Rare {cur_base}"
                        )
                        rare_title_zh = (
                            f"满品质镶符文稀有 {cur_base_zh}"
                            if has_topoff
                            else f"高T词缀稀有 {cur_base_zh}"
                        )
                        best_offline_roi = s_roi
                        best_offline = UpgradeRecommendation(
                            rank=0,
                            slot=eq_slot,
                            slot_zh=_slot_zh(eq_slot),
                            upgrade_kind="rare_upgrade",
                            title_en=rare_title_en,
                            title_zh=rare_title_zh,
                            current_item_en=cur_en,
                            current_item_zh=cur_zh,
                            estimated_cost_divine=slot_cap_div,
                            estimated_cost_exalted=(
                                round(slot_cap_div * divine_exalted, 1)
                                if divine_exalted is not None
                                else None
                            ),
                            cost_basis="budget_target",
                            dps_before=round(s_diff.full_dps_before, 1),
                            dps_after=round(s_diff.full_dps_after, 1),
                            dps_delta=round(s_diff.full_dps_delta, 1),
                            dps_pct=round(s_diff.full_dps_pct, 2),
                            ehp_before=round(s_diff.total_ehp_before, 1),
                            ehp_after=round(s_diff.total_ehp_after, 1),
                            ehp_delta=round(s_diff.total_ehp_delta, 1),
                            ehp_pct=round(s_diff.total_ehp_pct, 2),
                            life_delta=round(s_diff.life_delta, 1),
                            es_delta=round(s_diff.es_delta, 1),
                            resist_deltas={k: round(v, 1) for k, v in s_diff.resist_deltas.items()},
                            dps_per_divine=round(s_diff.full_dps_delta / slot_cap_div, 1),
                            ehp_per_divine=round(s_diff.total_ehp_delta / slot_cap_div, 1),
                            priority_score_per_divine=round(s_roi, 3),
                            key_affixes_en=key_aff_en,
                            key_affixes_zh=key_aff_zh,
                            rationale_en=(
                                f"{eq_slot} ({cur_en}) has high marginal scaling on "
                                f"{', '.join(key_aff_en[:2]) or 'core affixes'} — allocating "
                                f"~{slot_cap_div:g}D yields {s_diff.full_dps_pct:+.1f}% DPS and "
                                f"{s_diff.total_ehp_pct:+.1f}% EHP.{res_clause_en}"
                            ),
                            rationale_zh=(
                                f"{_slot_zh(eq_slot)}（{cur_zh}）在 "
                                f"{'、'.join(key_aff_zh[:2]) or '核心词缀'} 上边际收益最高；"
                                f"分配约 {slot_cap_div:g}D 预算可获 "
                                f"{s_diff.full_dps_pct:+.1f}% 伤害"
                                f"与 {s_diff.total_ehp_pct:+.1f}% 有效生命。{res_clause_zh}"
                            ),
                            trade_filter_hint_en=hint_en,
                            trade_filter_hint_zh=hint_zh,
                            trade_url=t_url,
                            trade2_query=t_query,
                            candidate_item_text=cand_txt,
                        )

            # Check if a cheap Quality + Rune craft top-off on the existing item has even higher ROI
            if eq_slot in topoff_raw_by_slot and f"topoff::{eq_slot}" in probe_results:
                top_txt, applied_list, top_base = topoff_raw_by_slot[eq_slot]
                t_raw = probe_results[f"topoff::{eq_slot}"]
                t_diff = _to_item_upgrade_diff(t_raw, item_text=top_txt)
                t_score = _priority_gain_score(t_diff, baseline, resolved_priority)
                craft_div = min(slot_cap_div, max(0.1, round(min(0.4, resolved_budget * 0.08), 2)))
                t_roi = t_score / max(0.15, craft_div)
                if t_score > 0 and (
                    best_offline is None or (t_roi > best_offline_roi * 1.35 and t_score >= 3.0)
                ):
                    applied_zh = [_localize_topoff_action_zh(a) for a in applied_list]
                    t_query = _decorate_trade2_query_with_budget(
                        weights.trade2_weighted_filter,
                        slot_budget_divine=craft_div,
                        divine_exalted=divine_exalted,
                        character_level=baseline.level,
                    )
                    hint_en, hint_zh = _format_trade_filter_hints(
                        eq_slot, top_base, applied_list, applied_zh, craft_div, "craft_topoff"
                    )
                    best_offline = UpgradeRecommendation(
                        rank=0,
                        slot=eq_slot,
                        slot_zh=_slot_zh(eq_slot),
                        upgrade_kind="craft_topoff",
                        title_en=f"Top-Off Equipped {top_base} (20% Qual + Runes)",
                        title_zh=f"打满当前 {cur_base_zh}（20%品质 + 符文孔）",
                        current_item_en=cur_en,
                        current_item_zh=cur_zh,
                        estimated_cost_divine=craft_div,
                        estimated_cost_exalted=(
                            round(craft_div * divine_exalted, 1)
                            if divine_exalted is not None
                            else None
                        ),
                        cost_basis="craft_topoff",
                        dps_before=round(t_diff.full_dps_before, 1),
                        dps_after=round(t_diff.full_dps_after, 1),
                        dps_delta=round(t_diff.full_dps_delta, 1),
                        dps_pct=round(t_diff.full_dps_pct, 2),
                        ehp_before=round(t_diff.total_ehp_before, 1),
                        ehp_after=round(t_diff.total_ehp_after, 1),
                        ehp_delta=round(t_diff.total_ehp_delta, 1),
                        ehp_pct=round(t_diff.total_ehp_pct, 2),
                        life_delta=round(t_diff.life_delta, 1),
                        es_delta=round(t_diff.es_delta, 1),
                        resist_deltas={k: round(v, 1) for k, v in t_diff.resist_deltas.items()},
                        dps_per_divine=round(t_diff.full_dps_delta / craft_div, 1),
                        ehp_per_divine=round(t_diff.total_ehp_delta / craft_div, 1),
                        priority_score_per_divine=round(t_roi, 3),
                        key_affixes_en=applied_list,
                        key_affixes_zh=applied_zh,
                        rationale_en=(
                            f"Instant guaranteed ROI on equipped {cur_en}: "
                            f"{', '.join(applied_list)} adds {t_diff.full_dps_pct:+.1f}% DPS / "
                            f"{t_diff.total_ehp_pct:+.1f}% EHP for ~{craft_div:g}D."
                        ),
                        rationale_zh=(
                            f"零风险立竿见影提升：给当前 {cur_zh} 补齐 {'、'.join(applied_zh)}，"
                            f"仅需约 {craft_div:g}D 即可稳定获得 "
                            f"{t_diff.full_dps_pct:+.1f}% 伤害 / "
                            f"{t_diff.total_ehp_pct:+.1f}% 有效生命。"
                        ),
                        trade_filter_hint_en=hint_en,
                        trade_filter_hint_zh=hint_zh,
                        trade_url=_build_prefilled_trade_url(resolved_league, t_query),
                        trade2_query=t_query,
                        candidate_item_text=top_txt,
                    )

            if best_offline is not None:
                candidate_pool.append(best_offline)

        # 3. Rank by Priority Score per Divine & select Top-K within budget_divine
        candidate_pool.sort(
            key=lambda c: (
                -c.priority_score_per_divine,
                -c.dps_pct if resolved_priority != "ehp" else -c.ehp_pct,
                c.estimated_cost_divine,
            )
        )

        selected: list[UpgradeRecommendation] = []
        spent_div = 0.0
        used_slots: set[str] = set()
        for cand in candidate_pool:
            if len(selected) >= limit_k:
                break
            if cand.slot in used_slots:
                continue
            if round(spent_div + cand.estimated_cost_divine, 4) > round(resolved_budget + 1e-6, 4):
                continue
            used_slots.add(cand.slot)
            spent_div = round(spent_div + cand.estimated_cost_divine, 2)
            cand.rank = len(selected) + 1
            selected.append(cand)

        # 4. Joint PoB2 evaluation of all selected Top-K upgrades together!
        projected_dps = baseline.effective_dps
        projected_ehp = baseline.total_ehp
        baseline_resists = {
            "fire": round(baseline.fire_resist, 1),
            "cold": round(baseline.cold_resist, 1),
            "lightning": round(baseline.lightning_resist, 1),
            "chaos": round(baseline.chaos_resist, 1),
        }
        projected_resists = dict(baseline_resists)

        report_warnings: list[str] = list(audit.warnings[:6])
        combo_items = [
            {
                "slot": u.slot,
                "itemText": u.candidate_item_text,
                "requiredLevel": 0,
            }
            for u in selected
            if u.candidate_item_text
        ]
        if combo_items:
            try:
                with lock_ctx:
                    combo_res = svc.bridge.call(
                        "measure_budget_combination",
                        {"slot": scratch, "items": combo_items},
                    )
                rejection = combo_res.get("rejection")
                if rejection:
                    rej_msg = (
                        f"Combined upgrade projection rejected by PoB2 ({rejection}); "
                        "verify multi-slot attribute, level, and offhand compatibility "
                        "before equipping all items together."
                    )
                    report_warnings = [rej_msg, *report_warnings[:5]]
                elif combo_res.get("stats"):
                    after_stats = _to_build_stats(
                        combo_res["stats"],
                        character=combo_res.get("character"),
                        skills=combo_res.get("skills"),
                        tree=combo_res.get("tree"),
                    )
                    projected_dps = after_stats.effective_dps
                    projected_ehp = after_stats.total_ehp
                    projected_resists = {
                        "fire": round(after_stats.fire_resist, 1),
                        "cold": round(after_stats.cold_resist, 1),
                        "lightning": round(after_stats.lightning_resist, 1),
                        "chaos": round(after_stats.chaos_resist, 1),
                    }
            except Pob2BridgeError:
                projected_dps = baseline.effective_dps + sum(u.dps_delta for u in selected)
                projected_ehp = baseline.total_ehp + sum(u.ehp_delta for u in selected)

        comb_dps_delta = round(projected_dps - baseline.effective_dps, 1)
        comb_dps_pct = (
            round((comb_dps_delta / baseline.effective_dps) * 100.0, 2)
            if baseline.effective_dps > 0
            else 0.0
        )
        comb_ehp_delta = round(projected_ehp - baseline.total_ehp, 1)
        comb_ehp_pct = (
            round((comb_ehp_delta / baseline.total_ehp) * 100.0, 2)
            if baseline.total_ehp > 0
            else 0.0
        )

        return UpgradeAuditReport(
            patch=POE2_PATCH,
            league=resolved_league,
            priority=resolved_priority,
            budget_divine=resolved_budget,
            estimated_spend_divine=spent_div,
            divine_exalted_rate=divine_exalted,
            pricing_mode=pricing_mode,
            offline_reason=offline_reason,
            dewatered=dewater,
            character_name=char_label,
            class_name=cls_en,
            class_name_zh=_zh_name("class", cls_en) or cls_en,
            ascendancy_name=asc_en,
            ascendancy_name_zh=_zh_name("ascendancy", asc_en) if asc_en else None,
            level=baseline.level,
            main_skill=skill_en,
            main_skill_zh=_zh_name("skill", skill_en) if skill_en else None,
            raw_dps=round(raw_stats.effective_dps, 1),
            baseline_dps=round(baseline.effective_dps, 1),
            projected_dps=round(projected_dps, 1),
            combined_dps_delta=comb_dps_delta,
            combined_dps_pct=comb_dps_pct,
            dps_inflation_pct=round(audit.dps_inflation_pct, 2),
            baseline_ehp=round(baseline.total_ehp, 1),
            projected_ehp=round(projected_ehp, 1),
            combined_ehp_delta=comb_ehp_delta,
            combined_ehp_pct=comb_ehp_pct,
            life=round(baseline.life, 1),
            energy_shield=round(baseline.energy_shield, 1),
            spirit_unreserved=baseline.spirit_unreserved,
            spirit_total=baseline.spirit_total,
            movement_speed_mod=round(baseline.movement_speed_mod, 2),
            chaos_immune=baseline.chaos_immune,
            baseline_resists=baseline_resists,
            projected_resists=projected_resists,
            pinnacle_ready=audit.pinnacle_ready,
            bottlenecks=list(audit.bottlenecks),
            bottlenecks_zh=bottlenecks_zh,
            warnings=report_warnings,
            slot_weaknesses=slot_weaknesses,
            top_upgrades=selected,
        )
    finally:
        with lock_ctx:
            try:
                if prev_active:
                    svc.bridge.call(
                        "switch_slot", {"slot": prev_active, "createIfMissing": False}
                    )
            except Exception:
                pass
            try:
                svc.bridge.call("delete_slot", {"slot": scratch})
            except Exception:
                pass
        if owns_svc:
            svc.close()
