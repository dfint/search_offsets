import binascii
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import lief
from loguru import logger
from omegaconf import DictConfig
from rich import print  # noqa: A004

from search_offsets.config import with_config
from search_offsets.detect_df_version import detect_df_version
from search_offsets.detect_steam_api import detect_steam_api
from search_offsets.patterns import (
    Pattern,
    check_pattern,
    group_patterns,
    load_patterns,
)
from search_offsets.render_template import init_jinja_env

root_dir = Path(__file__).parent.parent


def search_offsets(path: str | Path, patterns: list[Pattern]) -> Mapping[str, list[int]]:
    """
    Search patterns in the given file.
    """
    patterns_dict: Mapping[int, list[Pattern]] = group_patterns(patterns)

    found = defaultdict(list)

    data = Path(path).read_bytes()
    for i, c in enumerate(data):
        possible_patterns = patterns_dict.get(c, [])
        for pattern in possible_patterns:
            if check_pattern(data, i, pattern.pattern):
                found[pattern.name].append(i)

    return found


def process_offsets(
    binary: lief.PE.Binary | lief.ELF.Binary,
    pattern_names: Iterable[Pattern],
    found: Mapping[str, list[int]],
) -> Iterable[tuple[str, int | None]]:
    """
    Prepare found offsets for template rendering.
    """
    for pattern in pattern_names:
        pattern_name = pattern.name
        if not found[pattern_name]:
            yield pattern_name, None
            continue

        for i, offset in enumerate(found[pattern_name]):
            suffix = "" if i == 0 else f"_{i}"
            name = pattern_name + suffix
            addr = (
                binary.offset_to_rva(offset)
                if isinstance(binary, lief.PE.Binary)
                else binary.offset_to_virtual_address(offset)
            )
            yield name, addr if isinstance(addr, int) else None


def print_offsets(offsets: Mapping[str, int | None]) -> None:
    """
    Print found offsets to the console.
    """
    for key, value in offsets.items():
        if value is None:
            print(f"{key}: NOT FOUND")
        else:
            print(f"{key} = 0x{value:X}")


def change_dir_path_to_file_path(path: Path) -> Path | None:
    """Change directory path to file path if needed."""
    if path.is_file():
        return path

    for file_name in ("Dwarf Fortress.exe", "dwarfort"):
        file_path = path / file_name
        if file_path.exists():
            return file_path

    return None


def validate_offset(name: str, found_offsets: Mapping[str, list[int]], count: int) -> None:
    """Check one offset."""
    offsets = found_offsets[name]
    if len(offsets) != count:
        offsets_str = ", ".join(hex(item) for item in offsets)
        logger.warning(f"Found wrong number of offsets for '{name}' pattern: {len(offsets)=}, {offsets_str=}")


def validate_offsets(found: Mapping[str, list[int]]) -> None:
    """Check found offsets."""
    for key in found:
        count = 1
        if key == "lower_case_string":
            count = 2  # the same pattern for simplify_string and lower_case_string
        validate_offset(key, found, count)


@dataclass
class _Config:
    patterns: Path
    elf_patterns: Path = Path("fn_byte_patterns_elf.ffsess")
    path: Path | None = None
    paths: list[Path] = field(default_factory=list)
    version_name: str | None = None
    autogenerate_version_name: bool = False


def get_format_name(parsed_binary: Any) -> str:  # noqa: ANN401
    """
    Get format name of a parsed binary.

    Getting format name from class module instead of using `.format` attribute
    because `COFF.Binary` class doesn't have the attribute.
    See https://github.com/lief-project/LIEF/issues/1292
    """
    module: str = parsed_binary.__class__.__module__
    return module.rpartition(".")[-1]


def process_game_directory(config: DictConfig, path: Path) -> None:  # noqa: PLR0915
    """
    Process the given portable executable file, print its checksum (time stamp) and offsets of the found patterns.
    """
    print(f"{path=}")
    print(f"{config.patterns=}")
    print(f"{config.version_name=}")
    print(f"{config.autogenerate_version_name=}")
    print()

    file_path = change_dir_path_to_file_path(path)
    if file_path is None:
        print("Executable file not found. Skipping.")
        return

    if path != file_path:
        print(f"Directory path changed to file path: {file_path!r}")

    version_name = config.get("version_name", None)
    with file_path.open("rb") as executable:
        parsed_binary = lief.parse(executable)
        if parsed_binary is None:
            msg = f"Unknown format of file {file_path.name}"
            raise TypeError(msg)

        format_name = get_format_name(parsed_binary)

        if isinstance(parsed_binary, lief.PE.Binary):
            checksum = parsed_binary.header.time_date_stamps
        elif isinstance(parsed_binary, lief.ELF.Binary):
            executable.seek(0)
            checksum = binascii.crc32(executable.read())
        else:
            msg = f"Unsupported file format: {format_name}"
            raise TypeError(msg)

        print(f"Detected file format: {format_name}")

        print(f"checksum = 0x{checksum:X}")

        executable.seek(0)
        version = detect_df_version(executable.read())
        print(f"Detected DF version = {version}")

        steam_detected = detect_steam_api(parsed_binary)
        print(f"Steam api detected: {steam_detected}")

        if config.autogenerate_version_name:
            steam = "steam" if steam_detected else "other"
            os_part = "win64" if isinstance(parsed_binary, lief.PE.Binary) else "linux64"
            version_name = f"{version} {steam} {os_part}"
            print(f"Generated version name: {version_name}")

    if isinstance(parsed_binary, lief.ELF.Binary):
        patterns_path = config.elf_patterns
        template_name = "linux_offsets.toml.jinja"
    else:
        patterns_path = config.patterns
        template_name = "windows_offsets.toml.jinja"

    patterns = load_patterns(patterns_path)
    found = search_offsets(file_path, patterns)
    validate_offsets(found)
    processed = dict(process_offsets(parsed_binary, patterns, found))
    print_offsets(processed)
    if any(not row for row in processed.values()):
        print("Not all offsets are found")
        return

    if version_name:
        jinja_env = init_jinja_env()
        template = jinja_env.get_template(template_name)
        result = template.render(**processed, checksum=checksum, version_name=version_name)
        file_name = f"offsets_{version_name.replace(' ', '_')}.toml"
        (root_dir / file_name).write_text(result, encoding="utf-8")
        print(f"Created {file_name} file")


@with_config(_Config, "defaults.yaml", ".config.yaml")
def main(config: DictConfig) -> None:
    """
    Find DF executables in directory specified in config.path or a list of directories in config.paths,
    get offsets from executables.
    """
    if config.path:
        config.paths.append(config.path)

    for configured_path in config.paths:
        path = Path(configured_path).expanduser()
        if not path.is_dir():
            print(f"Path not found or not a directory: '{path}'")
            print("Skipping...")
            print()
            continue

        process_game_directory(config, path)
        print()



if __name__ == "__main__":
    main()
