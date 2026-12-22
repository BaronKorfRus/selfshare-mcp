"""Skills over MCP and the published texts they are built from.

``.agents/skills/<name>`` is the single source: the same files are installed
into a client, served as MCP resources, exposed as prompts, and advertised by
the SEP-2640 ``skills/list``/``skills/get`` methods.

The SDK 2.3.0 ships the generic extension API but not the ``Skills`` extension
itself, so the two required methods are implemented here on ``MethodBinding``
without private package APIs.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp.server.extension import Extension, MethodBinding
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.prompts import Prompt
from mcp.server.mcpserver.resources import TextResource
from mcp.shared.exceptions import MCPError
from mcp.types import INVALID_PARAMS
from pydantic import BaseModel

SKILLS_EXTENSION_ID = "io.modelcontextprotocol/skills"
SKILL_URI_PREFIX = "skill://share/"

_TEXT_SUFFIXES = {".mjs": "text/javascript", ".md": "text/markdown", ".py": "text/x-python", ".txt": "text/plain"}


@dataclass(frozen=True)
class SkillFile:
    uri: str
    rel: str
    mime: str
    text: str
    digest: str
    size: int


@dataclass(frozen=True)
class SkillEntry:
    name: str
    description: str
    uri: str
    files: tuple[SkillFile, ...]

    @property
    def text(self) -> str:
        return next(file.text for file in self.files if file.rel == "SKILL.md")


def _frontmatter(text: str) -> dict[str, str]:
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end < 0:
        return {}
    values: dict[str, str] = {}
    for line in text[3:end].splitlines():
        key, separator, value = line.partition(":")
        if not separator:
            continue
        clean = value.strip()
        if clean.startswith('"') and clean.endswith('"') and len(clean) >= 2:
            clean = clean[1:-1]
        values[key.strip()] = clean
    return values


def _skill_files(base: Path, name: str) -> tuple[SkillFile, ...]:
    files: list[SkillFile] = []
    for path in sorted(base.rglob("*")):
        if not path.is_file() or any(part.startswith(".") for part in path.relative_to(base).parts):
            continue
        suffix = path.suffix.lower()
        mime = _TEXT_SUFFIXES.get(suffix)
        if mime is None:
            continue
        rel = path.relative_to(base).as_posix()
        data = path.read_bytes()
        text = data.decode("utf-8")
        files.append(
            SkillFile(
                uri=f"{SKILL_URI_PREFIX}{name}/{rel}",
                rel=rel,
                mime=mime,
                text=text,
                digest=f"sha256:{hashlib.sha256(data).hexdigest()}",
                size=len(data),
            )
        )
    return tuple(files)


def load_catalog(skills_dir: str | Path) -> list[SkillEntry]:
    root = Path(skills_dir)
    if not root.is_dir():
        return []
    entries: list[SkillEntry] = []
    for child in sorted(root.iterdir()):
        skill_md = child / "SKILL.md"
        if not child.is_dir() or not skill_md.is_file():
            continue
        files = _skill_files(child, child.name)
        if not files:
            continue
        frontmatter = _frontmatter(skill_md.read_text(encoding="utf-8"))
        entries.append(
            SkillEntry(
                name=frontmatter.get("name", child.name),
                description=frontmatter.get("description", ""),
                uri=f"{SKILL_URI_PREFIX}{child.name}/SKILL.md",
                files=files,
            )
        )
    return entries


# --- SEP-2640 wire models ----------------------------------------------------


class ListSkillsParams(BaseModel):
    cursor: str | None = None


class GetSkillParams(BaseModel):
    uri: str


class SkillResourceModel(BaseModel):
    uri: str
    digest: str
    size: int


class SkillModel(BaseModel):
    uri: str
    frontmatter: dict[str, Any]
    resources: list[SkillResourceModel]


class ListSkillsResult(BaseModel):
    skills: list[SkillModel]


class GetSkillResult(BaseModel):
    skill: SkillModel


def _wire(entry: SkillEntry) -> SkillModel:
    return SkillModel(
        uri=entry.uri,
        frontmatter={"name": entry.name, "description": entry.description},
        resources=[
            SkillResourceModel(uri=file.uri, digest=file.digest, size=file.size)
            for file in entry.files
        ],
    )


class SkillsExtension(Extension):
    """Minimal SEP-2640 server: ``skills/list`` and ``skills/get``."""

    identifier = SKILLS_EXTENSION_ID

    def __init__(self, catalog: list[SkillEntry]) -> None:
        self.catalog = list(catalog)

    def methods(self):
        return [
            MethodBinding(
                method="skills/list",
                params_type=ListSkillsParams,
                handler=self._list,
            ),
            MethodBinding(
                method="skills/get",
                params_type=GetSkillParams,
                handler=self._get,
            ),
        ]

    async def _list(self, ctx, params: ListSkillsParams) -> ListSkillsResult:
        return ListSkillsResult(skills=[_wire(entry) for entry in self.catalog])

    async def _get(self, ctx, params: GetSkillParams) -> GetSkillResult:
        for entry in self.catalog:
            if entry.uri == params.uri:
                return GetSkillResult(skill=_wire(entry))
        raise MCPError(code=INVALID_PARAMS, message=f"unknown skill: {params.uri}")


def register_catalog(server: MCPServer, catalog: list[SkillEntry]) -> None:
    """Serve every skill file as a resource and every skill as a prompt."""
    for entry in catalog:
        for file in entry.files:
            server.add_resource(
                TextResource(
                    uri=file.uri,
                    name=f"{entry.name}/{file.rel}",
                    description=entry.description,
                    mime_type=file.mime,
                    text=file.text,
                )
            )

        def _render(entry: SkillEntry = entry) -> str:
            return entry.text

        server.add_prompt(
            Prompt.from_function(
                _render, name=entry.name, description=entry.description
            )
        )


def default_skills_dir() -> Path:
    """Repository layout first, then the path copied into the image."""
    root = Path(__file__).resolve().parents[1] / ".agents" / "skills"
    if root.is_dir():
        return root
    return Path("/app/.agents/skills")
