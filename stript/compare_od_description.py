"""Compare object dictionary tables in object_dictory.md with the project EDS files.

Uses only the Python standard library. Run from any working directory:
    python scripts/Python/compare_od_description.py
"""

import configparser
import io
import re
from dataclasses import dataclass
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parents[1]
MARKDOWN_PATH = SCRIPT_DIR / "object_dictory.md"
EDS_PATHS = {
    "Bootloader": PROJECT_ROOT / "src" / "bootloader" / "obj_dic" / "bootloader.eds",
    "Application": PROJECT_ROOT / "src" / "application" / "obj_dic" / "application.eds",
}

INDEX_RE = re.compile(r"^0x([0-9A-Fa-f]{1,4})$")
SUB_RE = re.compile(r"Sub\s*\[\s*(\d+)\s*(?:~\s*(\d+)\s*)?\]", re.IGNORECASE)
EDS_SECTION_RE = re.compile(r"^([0-9A-Fa-f]{4})(?:sub([0-9A-Fa-f]+))?$", re.IGNORECASE)

EDS_DATA_TYPES = {
    0x0001: "BOOLEAN",
    0x0002: "INTEGER8",
    0x0003: "INTEGER16",
    0x0004: "INTEGER32",
    0x0005: "UNSIGNED8",
    0x0006: "UNSIGNED16",
    0x0007: "UNSIGNED32",
    0x0008: "REAL32",
    0x0009: "VISIBLE_STRING",
    0x000A: "OCTET_STRING",
    0x000B: "UNICODE_STRING",
    0x000F: "DOMAIN",
    0x0010: "INTEGER24",
    0x0011: "REAL64",
    0x0012: "INTEGER40",
    0x0013: "INTEGER48",
    0x0014: "INTEGER56",
    0x0015: "INTEGER64",
    0x0016: "UNSIGNED24",
    0x0018: "UNSIGNED40",
    0x0019: "UNSIGNED48",
    0x001A: "UNSIGNED56",
    0x001B: "UNSIGNED64",
}


@dataclass(frozen=True)
class Entry:
    index: int
    subindex: int
    name: str = ""
    data_type: str = ""
    access: str = ""
    pdo_mapping: object = None
    name_comparable: bool = True
    default_value: str = ""

    @property
    def key(self):
        return self.index, self.subindex


@dataclass
class Dictionary:
    name: str
    entries: dict
    grouped_indices: set
    pdo_documented_indices: set
    pdo_value_checks: list

    @property
    def indices(self):
        return {index for index, _ in self.entries} | self.pdo_documented_indices


def split_markdown_row(line):
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def clean_cell(value):
    return value.strip().strip("`").strip()


def parse_access(value):
    normalized = clean_cell(value).upper()
    if normalized in {"RO", "READ ONLY"}:
        return "RO"
    if normalized in {"RW", "READ/WRITE", "READ-WRITE"}:
        return "RW"
    if normalized in {"WO", "WRITE ONLY"}:
        return "WO"
    return "" if not normalized or "NOT SPECIFIED IN THIS DOCUMENT" in normalized else normalized


def parse_markdown_type(value):
    normalized = clean_cell(value).lower().replace(" ", "")
    if not normalized or normalized == "notspecifiedinthisdocument":
        return ""
    aliases = {
        "bool": "BOOLEAN",
        "boolean": "BOOLEAN",
        "int8": "INTEGER8",
        "int16": "INTEGER16",
        "int32": "INTEGER32",
        "uint8": "UNSIGNED8",
        "uint16": "UNSIGNED16",
        "uint32": "UNSIGNED32",
        "uint64": "UNSIGNED64",
        "domain": "DOMAIN",
        "string": "VISIBLE_STRING",
    }
    if normalized.startswith("string["):
        return "VISIBLE_STRING"
    return aliases.get(normalized, normalized.upper())


def parse_pdo_mapping(value):
    normalized = clean_cell(value).lower()
    if normalized.startswith(("是", "yes", "true")):
        return True
    if normalized.startswith(("否", "no", "false")):
        return False
    return None


def parse_pdo_references(value):
    index_match = re.search(r"0x([0-9A-Fa-f]{1,4})", value)
    if not index_match:
        return None, []

    subindices = []
    for first_text, last_text in re.findall(r"(?:Sub)?\s*\[\s*(\d+)\s*(?:~\s*(\d+)\s*)?\]", value, re.IGNORECASE):
        first = int(first_text)
        last = int(last_text) if last_text else first
        subindices.extend(range(first, last + 1))
    return int(index_match.group(1), 16), subindices


def parse_numeric_values(value):
    values = re.findall(r"0x[0-9A-Fa-f]+|(?<![\w.])\d+(?![\w.])", value)
    return [int(item, 0) for item in values]


def parse_pdo_summary(lines):
    documented_indices = set()
    value_checks = []
    in_pdo_table = False

    for line in lines:
        if not line.strip().startswith("|"):
            in_pdo_table = False
            continue
        cells = split_markdown_row(line)
        if len(cells) >= 5 and cells[0].strip().lower() == "pdo":
            in_pdo_table = True
            continue
        if not in_pdo_table or len(cells) < 5 or cells[0].startswith("---"):
            continue

        pdo_name, communication_ref, communication_values, mapping_ref, mapping_values = cells[:5]
        if not re.fullmatch(r"(?:R|T)PDO\d+", pdo_name.strip(), re.IGNORECASE):
            continue

        communication_index, communication_subindices = parse_pdo_references(communication_ref)
        mapping_index, mapping_subindices = parse_pdo_references(mapping_ref)
        if communication_index is not None:
            documented_indices.add(communication_index)
            values = parse_numeric_values(communication_values)
            for subindex, expected in zip(communication_subindices, values):
                value_checks.append((communication_index, subindex, expected, f"{pdo_name} communication"))

        if mapping_index is not None:
            documented_indices.add(mapping_index)
            values = [int(value, 16) for value in re.findall(r"0x([0-9A-Fa-f]{8})", mapping_values)]
            for subindex, expected in zip(mapping_subindices, values):
                value_checks.append((mapping_index, subindex, expected, f"{pdo_name} mapping"))

    return documented_indices, value_checks


def parse_markdown(path):
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    tables = []
    current_header = None
    current_rows = []

    def finish_table():
        nonlocal current_header, current_rows
        if current_header and "index" in current_header[0].lower() and "sub" in current_header[1].lower():
            tables.append((current_header, current_rows))
        current_header = None
        current_rows = []

    for line in lines:
        stripped = line.strip()
        if not stripped.startswith("|"):
            finish_table()
            continue
        cells = split_markdown_row(stripped)
        if len(cells) >= 5 and cells[0].lower() == "index" and cells[1].lower() == "sub":
            finish_table()
            current_header = cells
        elif current_header and cells and not all(re.fullmatch(r":?-{2,}:?", cell) for cell in cells):
            current_rows.append(cells)
    finish_table()

    if len(tables) < 2:
        raise ValueError(f"Expected Bootloader and Application OD tables in {path}, found {len(tables)}")

    dictionaries = {}
    for ordinal, (header, rows) in enumerate(tables[:2]):
        is_application = any("pdo" in column.lower() for column in header)
        name = "Application" if is_application else "Bootloader"
        if name in dictionaries:
            name = "Bootloader" if ordinal == 0 else "Application"

        description_col = next((i for i, col in enumerate(header) if "描述" in col or "description" in col.lower()), 2)
        type_col = next((i for i, col in enumerate(header) if "类型" in col or "type" in col.lower()), None)
        access_col = next((i for i, col in enumerate(header) if "访问" in col or "access" in col.lower()), None)
        pdo_col = next((i for i, col in enumerate(header) if "pdo" in col.lower()), None)

        entries = {}
        current_index = None
        for row in rows:
            row += [""] * max(0, len(header) - len(row))
            index_text = clean_cell(row[0])
            if index_text:
                match = INDEX_RE.match(index_text)
                if not match:
                    continue
                current_index = int(match.group(1), 16)
            if current_index is None:
                continue

            sub_text = clean_cell(row[1])
            sub_match = SUB_RE.search(sub_text)
            if sub_match:
                first = int(sub_match.group(1))
                last = int(sub_match.group(2) or first)
                subindices = range(first, last + 1)
                name_comparable = first == last
            else:
                # n.a. or an empty Sub cell represents the scalar object's sub-index 0.
                subindices = (0,)
                name_comparable = True

            name_value = clean_cell(row[description_col]) if description_col < len(row) else ""
            type_value = parse_markdown_type(row[type_col]) if type_col is not None and type_col < len(row) else ""
            access_value = parse_access(row[access_col]) if access_col is not None and access_col < len(row) else ""
            pdo_value = parse_pdo_mapping(row[pdo_col]) if pdo_col is not None and pdo_col < len(row) else None

            for subindex in subindices:
                entries[(current_index, subindex)] = Entry(
                    current_index,
                    subindex,
                    name_value,
                    type_value,
                    access_value,
                    pdo_value,
                    name_comparable,
                )

        dictionaries[name] = Dictionary(name, entries, set(), set(), [])

    pdo_indices, pdo_checks = parse_pdo_summary(lines)
    dictionaries["Application"].pdo_documented_indices.update(pdo_indices)
    dictionaries["Application"].pdo_value_checks.extend(pdo_checks)

    return dictionaries


def parse_eds(path, name):
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str
    raw_eds = path.read_bytes()
    try:
        eds_text = raw_eds.decode("utf-8-sig")
    except UnicodeDecodeError:
        eds_text = raw_eds.decode("cp1252")
    parser.read_file(io.StringIO(eds_text))

    objects = {}
    subobjects = {}
    for section in parser.sections():
        match = EDS_SECTION_RE.match(section)
        if not match:
            continue
        index = int(match.group(1), 16)
        sub_text = match.group(2)
        if sub_text is None:
            objects[index] = parser[section]
        else:
            subobjects.setdefault(index, {})[int(sub_text, 16)] = parser[section]

    entries = {}
    grouped_indices = set()
    for index, obj in objects.items():
        object_type = int(obj.get("ObjectType", "0"), 0)
        is_group = object_type in {0x08, 0x09}
        if is_group:
            grouped_indices.add(index)
            candidates = subobjects.get(index, {})
        else:
            candidates = {0: obj}

        for subindex, section in candidates.items():
            if subindex == 0 and is_group:
                continue
            dtype_raw = section.get("DataType", obj.get("DataType", ""))
            try:
                data_type = EDS_DATA_TYPES.get(int(dtype_raw, 0), f"0x{int(dtype_raw, 0):04X}")
            except ValueError:
                data_type = dtype_raw.upper()
            access_raw = section.get("AccessType", obj.get("AccessType", ""))
            access = {
                "RO": "RO",
                "CONST": "RO",
                "RW": "RW",
                "RWW": "RW",
                "WO": "WO",
            }.get(access_raw.upper(), access_raw.upper())
            pdo_raw = section.get("PDOMapping", obj.get("PDOMapping", ""))
            pdo_mapping = pdo_raw.strip() == "1" if pdo_raw.strip() in {"0", "1"} else None
            entries[(index, subindex)] = Entry(
                index,
                subindex,
                section.get("ParameterName", obj.get("ParameterName", "")).strip(),
                data_type,
                access,
                pdo_mapping,
                default_value=section.get("DefaultValue", "").strip(),
            )

    return Dictionary(name, entries, grouped_indices, set(), [])


def normalize_default_value(value):
    value = value.strip()
    if "$NODEID" in value.upper():
        match = re.search(r"\+\s*(0x[0-9A-Fa-f]+|\d+)", value)
        return int(match.group(1), 0) if match else None
    try:
        return int(value, 0)
    except ValueError:
        return None


def normalize_name(value):
    value = re.sub(r"\([^)]*\)", "", value.casefold())
    value = re.sub(r"\bmanufacturer\b|\bsetup\b", "", value)
    value = re.sub(r"\bhw\b", "hardware", value)
    value = re.sub(r"\bsw\b", "software", value)
    return re.sub(r"[\W_]+", "", value, flags=re.UNICODE)


def format_key(key):
    index, subindex = key
    return f"0x{index:04X}:{subindex:02X}"


def compare(markdown_dict, eds_dict):
    differences = []
    md_indices = markdown_dict.indices
    eds_indices = eds_dict.indices | eds_dict.grouped_indices

    for index in sorted(md_indices - eds_indices):
        differences.append(("Markdown-only object", f"0x{index:04X}", "documented", "not in EDS"))
    for index in sorted(eds_indices - md_indices):
        differences.append(("EDS-only object", f"0x{index:04X}", "not documented", "present in EDS"))

    md_keys = set(markdown_dict.entries)
    eds_keys = set(eds_dict.entries)
    explicit_md_indices = {index for index, _ in md_keys}
    shared_indices = md_indices & eds_indices & explicit_md_indices
    for key in sorted(key for key in md_keys - eds_keys if key[0] in shared_indices):
        differences.append(("Markdown-only sub-index", format_key(key), "documented", "not in EDS"))
    for key in sorted(key for key in eds_keys - md_keys if key[0] in shared_indices):
        differences.append(("EDS-only sub-index", format_key(key), "not documented", "present in EDS"))

    for key in sorted(md_keys & eds_keys):
        md_entry = markdown_dict.entries[key]
        eds_entry = eds_dict.entries[key]
        label = format_key(key)
        if (
            md_entry.name_comparable
            and md_entry.name
            and eds_entry.name
            and normalize_name(md_entry.name) != normalize_name(eds_entry.name)
        ):
            differences.append(("Name", label, md_entry.name, eds_entry.name))
        if md_entry.data_type and eds_entry.data_type and md_entry.data_type != eds_entry.data_type:
            differences.append(("Data type", label, md_entry.data_type, eds_entry.data_type))
        if md_entry.access and eds_entry.access and md_entry.access != eds_entry.access:
            differences.append(("Access", label, md_entry.access, eds_entry.access))
        if md_entry.pdo_mapping is not None and eds_entry.pdo_mapping is not None and md_entry.pdo_mapping != eds_entry.pdo_mapping:
            differences.append(("PDO mapping", label, str(md_entry.pdo_mapping), str(eds_entry.pdo_mapping)))

    for index, subindex, expected, pdo_name in markdown_dict.pdo_value_checks:
        key = (index, subindex)
        eds_entry = eds_dict.entries.get(key)
        actual = normalize_default_value(eds_entry.default_value) if eds_entry else None
        if actual != expected:
            expected_text = f"0x{expected:X}"
            actual_text = eds_entry.default_value if eds_entry and eds_entry.default_value else "not specified in EDS"
            differences.append((f"{pdo_name} value", format_key(key), expected_text, actual_text))

    return differences


def main():
    markdown_dicts = parse_markdown(MARKDOWN_PATH)
    overall_differences = 0

    for name, eds_path in EDS_PATHS.items():
        if not eds_path.is_file():
            print(f"[{name}] EDS not found: {eds_path}")
            overall_differences += 1
            continue

        md_dict = markdown_dicts[name]
        eds_dict = parse_eds(eds_path, name)
        differences = compare(md_dict, eds_dict)
        print(f"\n=== {name}: object_dictory.md vs {eds_path.name} ===")
        if not differences:
            print("No differences found in object/sub-index, name, type, access, and documented PDO mapping.")
            continue

        for category, key, md_value, eds_value in differences:
            print(f"[{category}] {key}: Markdown={md_value} | EDS={eds_value}")
        print(f"Differences: {len(differences)}")
        overall_differences += len(differences)

    print(f"\nOverall differences: {overall_differences}")
    return 1 if overall_differences else 0


if __name__ == "__main__":
    raise SystemExit(main())
