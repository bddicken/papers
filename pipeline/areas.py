"""Curated research areas for the Computer Science map.

OpenAlex assigns every work a fine-grained topic (about 300 of them inside
Computer Science) grouped into 11 subfields. The subfield grouping is too noisy
to draw with: cryptography and type systems both sit under "Artificial
Intelligence", for example. So each CS topic is mapped by hand to one of the
areas below; anything unmapped falls back on its subfield.

AREAS is ordered only for stable ids. The left-to-right order on the map is
computed from the citation graph (see layout.py).
"""

# key -> display name
AREAS = {
    "th": "Theory & Algorithms",
    "qc": "Quantum Computing",
    "sec": "Security & Cryptography",
    "net": "Networks & Communications",
    "sys": "Systems & Architecture",
    "se": "Software & Programming Languages",
    "db": "Data & Information Retrieval",
    "kr": "Knowledge & Reasoning",
    "ml": "Machine Learning",
    "nlp": "Language & Speech",
    "cv": "Vision & Imaging",
    "gfx": "Graphics & Visualization",
    "hci": "Human-Computer Interaction",
    "sig": "Signal & Audio Processing",
    "rob": "Robotics & Control",
    "opt": "Optimization & Soft Computing",
    "sci": "Scientific & Applied Computing",
    "soc": "Computing, Education & Society",
}
AREA_KEYS = list(AREAS)

# Short names, for labels drawn on the map itself
SHORT = {
    "th": "Theory", "qc": "Quantum", "sec": "Security", "net": "Networks", "sys": "Systems",
    "se": "Software", "db": "Data & IR", "kr": "Reasoning", "ml": "Machine Learning",
    "nlp": "Language", "cv": "Vision", "gfx": "Graphics", "hci": "HCI", "sig": "Signals",
    "rob": "Robotics", "opt": "Optimization", "sci": "Applied", "soc": "Society",
}
assert set(SHORT) == set(AREAS)

# Areas are coloured by group: eight hues is as many as stay tellable apart
# (including for colour-blind readers), so the 18 areas share 8 colours and
# are told apart inside a group by their position and label on the map.
GROUPS = {
    "theory": ("Theory & Quantum", ["th", "qc"]),
    "netsec": ("Networks & Security", ["net", "sec"]),
    "systems": ("Systems & Software", ["sys", "se"]),
    "data": ("Data & Knowledge", ["db", "kr"]),
    "learning": ("Machine Learning & Optimization", ["ml", "opt"]),
    "language": ("Language, Speech & Signals", ["nlp", "sig"]),
    "vision": ("Vision, Graphics & Interaction", ["cv", "gfx", "hci"]),
    "applied": ("Applied Computing & Society", ["rob", "sci", "soc"]),
}
GROUP_KEYS = list(GROUPS)
AREA_GROUP = {a: gi for gi, (g, (_, members)) in enumerate(GROUPS.items()) for a in members}
assert set(AREA_GROUP) == set(AREAS), "every area needs exactly one group"

SUBFIELD_DEFAULT = {
    1702: "ml", 1703: "th", 1704: "gfx", 1705: "net", 1706: "soc", 1707: "cv",
    1708: "sys", 1709: "hci", 1710: "soc", 1711: "sig", 1712: "se",
}

_MAP = {
    "ml": [10320, 10462, 10637, 11689, 11307, 12026, 11303, 11512, 11273, 12535, 12072, 11652,
           11901, 11612, 12611, 12814, 12676, 12761, 12205],
    "nlp": [10181, 10028, 10201, 10664, 12031, 11550, 13083, 13623, 12262, 12380, 13629],
    "cv": [10036, 10052, 10638, 10331, 10531, 10601, 10824, 10688, 11448, 11714, 10775, 11019,
           10627, 10812, 11105, 10057, 11165, 11439, 12549, 12923, 11605, 14339, 13579, 14319, 10828],
    "gfx": [10481, 10996, 10799],
    "hci": [10470, 10648, 10789, 10803, 11398, 11707, 14074, 10888, 10444, 13874],
    "sec": [10237, 10764, 10951, 11424, 11598, 10400, 11504, 13983, 11498, 10388, 11017, 12357,
            12122, 10270, 10734, 12519, 11800, 11644, 11614, 11693, 12479, 12034, 13999, 14042, 11241],
    "net": [12216, 10138, 10080, 10246, 10575, 10273, 10714, 11158, 11321, 10579, 10742, 10796,
            12203, 11478, 11896, 12801, 12879, 13553, 14353, 11704, 13038],
    "sys": [10715, 10772, 11181, 10829, 10054, 10904, 10933, 11032, 12326, 14067, 14098, 10101, 13182],
    "se": [10126, 10639, 10142, 11125, 12127, 11675, 10430, 12799, 10260, 10679, 10743, 11450,
           13197, 12423],
    "th": [11130, 11269, 10792, 10720, 10374, 11727, 11567, 11435, 12002, 11697, 12162, 12541,
           12536, 13523, 12288, 12292],
    "db": [10317, 10286, 10203, 13373, 10538, 12601, 12016, 13976, 13274, 14435, 13647, 14484, 11106],
    "kr": [10215, 11010, 10456, 13904, 10906, 11574, 14381, 13062, 12805, 11596],
    "opt": [10100, 10820, 11975, 10545, 10848, 11063, 13832],
    "qc": [10020, 10682],
    "sig": [12131, 11349, 10901, 10860, 10741, 11034, 10931, 11309, 11447],
    "rob": [10711, 13935, 12794, 10249, 11347, 10586],
    "sci": [10862, 11276, 12157, 13398, 13702, 13018, 13650, 13734, 14351, 10211, 13286, 12809,
            12100, 13615, 12564, 11187, 12874, 14215],
    "soc": [11902, 12128, 12260, 14335, 13674, 13559, 13851, 13898, 12469, 14254, 13745, 14455,
            13807, 10533, 11122, 12797, 12171, 14114, 14246, 13155, 13673, 11937, 14496, 11813,
            14414, 14516, 14430, 12863, 14330, 12338, 13166, 14498, 14216, 14103, 11370, 12408,
            13034, 12395, 14025, 13602, 13194, 13081, 14029, 13386, 14345, 13016, 13270, 14519,
            14307, 13867, 12943, 13913, 13681],
}

TOPIC_AREA = {t: a for a, ts in _MAP.items() for t in ts}
assert sum(len(v) for v in _MAP.values()) == len(TOPIC_AREA), "topic mapped to two areas"


def area_of(topic_id, subfield_id):
    a = TOPIC_AREA.get(topic_id)
    if a is None:
        a = SUBFIELD_DEFAULT.get(subfield_id, "sci")
    return AREA_KEYS.index(a)
