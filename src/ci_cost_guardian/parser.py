"""Parser seguro de workflows YAML do GitHub Actions."""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Any

import yaml

from ci_cost_guardian.i18n import tr
from ci_cost_guardian.models import (
    ConcurrencyConfig,
    Job,
    Step,
    TriggerConfig,
    Workflow,
)

MAX_WORKFLOW_BYTES = 2 * 1024 * 1024  # 2 MiB: proteção contra arquivos excessivos
MERGE_TAG = "tag:yaml.org,2002:merge"


class WorkflowParseError(Exception):
    """Erro levantado quando o arquivo não pode ser interpretado como workflow válido."""


def _make_line_loader(
    line_map: dict[tuple[int, str], int],
    span_map: dict[tuple[int, str], tuple[int, int]],
    file_path: str,
) -> type[yaml.SafeLoader]:
    """Cria um SafeLoader com suporte a merge keys, detecção de duplicatas e spans exatos."""

    class _LineLoader(yaml.SafeLoader):
        """Reject recursive or disproportionately expanded YAML before construction."""

        def get_single_data(self) -> Any:
            node = self.get_single_node()
            if node is None:
                return None
            pending = [(node, 0)]
            budget = 200_000
            while pending:
                current, depth = pending.pop()
                budget -= 1
                if depth > 100 or budget < 0:
                    raise WorkflowParseError(
                        tr("YAML expansion limit exceeded.", "Limite de expansão YAML excedido.")
                    )
                if isinstance(current, yaml.SequenceNode):
                    pending.extend((v, depth + 1) for v in current.value)
                elif isinstance(current, yaml.MappingNode):
                    pending.extend((v, depth + 1) for pair in current.value for v in pair)
            return self.construct_document(node)

    def _construct_mapping(
        loader: _LineLoader, node: yaml.MappingNode, deep: bool = False
    ) -> dict[Any, Any]:
        seen_keys: dict[Any, int] = {}
        for key_node, _ in node.value:
            if key_node.tag == MERGE_TAG:
                continue
            key = loader.construct_object(key_node, deep=deep)
            line = key_node.start_mark.line + 1
            if key in seen_keys:
                key_label = "on" if key is True else str(key)
                raise WorkflowParseError(
                    tr(
                        f"Duplicate YAML key '{key_label}' in {file_path} (lines {seen_keys[key]} and {line}).",
                        f"Chave YAML duplicada '{key_label}' em {file_path} "
                        f"(linhas {seen_keys[key]} e {line}).",
                    )
                )
            seen_keys[key] = line

        loader.flatten_mapping(node)

        mapping: dict[Any, Any] = {}
        for key_node, value_node in node.value:
            key = loader.construct_object(key_node, deep=deep)
            value = loader.construct_object(value_node, deep=deep)
            mapping[key] = value
            start_line = key_node.start_mark.line + 1
            raw_end = value_node.end_mark.line
            end_line = raw_end if value_node.end_mark.column == 0 else raw_end + 1
            end_line = max(start_line, end_line)
            line_map[(id(mapping), str(key))] = start_line
            span_map[(id(mapping), str(key))] = (start_line, end_line)
        return mapping

    _LineLoader.add_constructor(
        yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
        _construct_mapping,
    )
    return _LineLoader


def _as_str_list(value: Any) -> list[str] | None:
    if value is None:
        return None
    if isinstance(value, list):
        return [str(item) for item in value]
    return [str(value)]


def _parse_needs(value: Any) -> list[str]:
    """Extrai apenas referências `needs` estritamente string (única ou lista)."""
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, list):
        return [item for item in value if isinstance(item, str) and item.strip()]
    return []


def _parse_concurrency(
    raw_conc: Any,
    parent_dict: dict[Any, Any],
    line_map: dict[tuple[int, str], int],
) -> ConcurrencyConfig | None:
    if raw_conc is None:
        return None
    conc_line = line_map.get((id(parent_dict), "concurrency"))
    if isinstance(raw_conc, str):
        return ConcurrencyConfig(group=raw_conc, line_number=conc_line, raw=raw_conc)
    if isinstance(raw_conc, dict):
        return ConcurrencyConfig(
            group=raw_conc.get("group"),
            cancel_in_progress=raw_conc.get("cancel-in-progress"),
            line_number=conc_line,
            raw=raw_conc,
        )
    return ConcurrencyConfig(line_number=conc_line, raw=raw_conc)


def _parse_triggers(
    raw_on: Any,
    root_line: int | None,
    line_map: dict[tuple[int, str], int],
) -> dict[str, TriggerConfig]:
    triggers: dict[str, TriggerConfig] = {}
    if raw_on is None:
        return triggers
    if isinstance(raw_on, str):
        triggers[raw_on] = TriggerConfig(event=raw_on, line_number=root_line, raw=raw_on)
        return triggers
    if isinstance(raw_on, list):
        for item in raw_on:
            ev = str(item)
            triggers[ev] = TriggerConfig(event=ev, line_number=root_line, raw=item)
        return triggers
    if isinstance(raw_on, dict):
        for event_name, cfg in raw_on.items():
            ev = str(event_name)
            ev_line = line_map.get((id(raw_on), ev), root_line)
            if isinstance(cfg, dict):
                triggers[ev] = TriggerConfig(
                    event=ev,
                    branches=_as_str_list(cfg.get("branches")),
                    branches_ignore=_as_str_list(cfg.get("branches-ignore")),
                    tags=_as_str_list(cfg.get("tags")),
                    tags_ignore=_as_str_list(cfg.get("tags-ignore")),
                    paths=_as_str_list(cfg.get("paths")),
                    paths_ignore=_as_str_list(cfg.get("paths-ignore")),
                    types=_as_str_list(cfg.get("types")),
                    line_number=ev_line,
                    raw=cfg,
                )
            else:
                triggers[ev] = TriggerConfig(event=ev, line_number=ev_line, raw=cfg)
        return triggers
    return triggers


def _text(value: object) -> str | None:
    """Treat non-string commands and references as unavailable."""
    return value if isinstance(value, str) else None


def _parse_steps(
    raw_steps: Any,
    line_map: dict[tuple[int, str], int],
) -> list[Step]:
    if not isinstance(raw_steps, list):
        return []
    steps: list[Step] = []
    for item in raw_steps:
        if not isinstance(item, dict):
            continue
        step_line = None
        for first_key in item:
            step_line = line_map.get((id(item), str(first_key)))
            if step_line is not None:
                break
        with_args = item.get("with")
        steps.append(
            Step(
                name=_text(item.get("name")),
                uses=_text(item.get("uses")),
                run=_text(item.get("run")),
                with_args=with_args if isinstance(with_args, dict) else {},
                line_number=step_line,
                raw=item,
            )
        )
    return steps


def _parse_jobs(
    raw_jobs: Any,
    line_map: dict[tuple[int, str], int],
) -> dict[str, Job]:
    if not isinstance(raw_jobs, dict):
        return {}
    jobs: dict[str, Job] = {}
    for job_id, job_body in raw_jobs.items():
        jid = str(job_id)
        job_line = line_map.get((id(raw_jobs), jid))
        if not isinstance(job_body, dict):
            continue
        strategy = job_body.get("strategy")
        matrix = strategy.get("matrix") if isinstance(strategy, dict) else None
        fail_fast = strategy.get("fail-fast") if isinstance(strategy, dict) else None
        services = job_body.get("services")
        needs = _parse_needs(job_body.get("needs"))
        jobs[jid] = Job(
            id=jid,
            name=_text(job_body.get("name")),
            runs_on=job_body.get("runs-on"),
            uses=_text(job_body.get("uses")),
            if_condition=job_body.get("if"),
            steps=_parse_steps(job_body.get("steps"), line_map),
            strategy_matrix=matrix if isinstance(matrix, dict) else None,
            concurrency=_parse_concurrency(job_body.get("concurrency"), job_body, line_map),
            timeout_minutes=job_body.get("timeout-minutes"),
            container=job_body.get("container"),
            services=services if isinstance(services, dict) else {},
            line_number=job_line,
            raw=job_body,
            needs=needs,
            environment=job_body.get("environment"),
            strategy_fail_fast=fail_fast,
        )
    return jobs


def _build_node_spans(
    raw_data: dict[Any, Any],
    span_map: dict[tuple[int, str], tuple[int, int]],
    raw_lines: tuple[str, ...],
) -> dict[str, tuple[int, int]]:
    """Indexa intervalos reais (start_line, end_line) por caminho YAML."""
    spans: dict[str, tuple[int, int]] = {}

    def _trim_span(span: tuple[int, int]) -> tuple[int, int]:
        start, end = span
        while end > start and end <= len(raw_lines) and not raw_lines[end - 1].strip():
            end -= 1
        return (start, end)

    if (id(raw_data), "on") in span_map:
        spans["on"] = _trim_span(span_map[(id(raw_data), "on")])
        raw_on = raw_data.get("on")
        if isinstance(raw_on, dict):
            for ev in raw_on:
                key = (id(raw_on), str(ev))
                if key in span_map:
                    spans[f"on.{ev}"] = _trim_span(span_map[key])

    if (id(raw_data), "concurrency") in span_map:
        spans["concurrency"] = _trim_span(span_map[(id(raw_data), "concurrency")])

    raw_jobs = raw_data.get("jobs")
    if isinstance(raw_jobs, dict):
        for job_id, job_body in raw_jobs.items():
            jid = str(job_id)
            jkey = (id(raw_jobs), jid)
            if jkey in span_map:
                spans[f"jobs.{jid}"] = _trim_span(span_map[jkey])
            if not isinstance(job_body, dict):
                continue
            for sub in ("runs-on", "concurrency", "strategy", "timeout-minutes", "uses"):
                skey = (id(job_body), sub)
                if skey in span_map:
                    spans[f"jobs.{jid}.{sub}"] = _trim_span(span_map[skey])
            raw_strat = job_body.get("strategy")
            if isinstance(raw_strat, dict) and (id(raw_strat), "matrix") in span_map:
                spans[f"jobs.{jid}.strategy.matrix"] = _trim_span(
                    span_map[(id(raw_strat), "matrix")]
                )
            raw_steps = job_body.get("steps")
            if isinstance(raw_steps, list):
                for idx, step in enumerate(raw_steps):
                    if isinstance(step, dict):
                        if (id(step), "run") in span_map:
                            spans[f"jobs.{jid}.steps.{idx}.run"] = _trim_span(
                                span_map[id(step), "run"]
                            )
                        if (id(step), "uses") in span_map:
                            spans[f"jobs.{jid}.steps.{idx}.uses"] = _trim_span(
                                span_map[id(step), "uses"]
                            )
                        step_starts: list[int] = []
                        step_ends: list[int] = []
                        for k in step:
                            if (id(step), str(k)) in span_map:
                                s, e = span_map[(id(step), str(k))]
                                step_starts.append(s)
                                step_ends.append(e)
                        if step_starts:
                            spans[f"jobs.{jid}.steps.{idx}"] = _trim_span(
                                (min(step_starts), max(step_ends))
                            )
    return spans


def is_circle(path: str | Path) -> bool:
    """Match only the CircleCI configuration path."""
    return Path(path).parts[-2:] == (".circleci", "config.yml")


def parse_workflow_text(content: str, file_path: str = "<memory>") -> Workflow:
    """Faz o parsing de uma string YAML para um objeto Workflow normalizado."""
    if len(content.encode("utf-8")) > MAX_WORKFLOW_BYTES:
        raise WorkflowParseError(tr("Workflow exceeds 2 MiB.", "Workflow excede 2 MiB."))
    if not content.strip():
        raise WorkflowParseError(
            tr(f"Empty workflow file: {file_path}", f"Arquivo de workflow vazio: {file_path}")
        )

    line_map: dict[tuple[int, str], int] = {}
    span_map: dict[tuple[int, str], tuple[int, int]] = {}
    loader = _make_line_loader(line_map, span_map, file_path)
    try:
        raw_data = yaml.load(content, Loader=loader)
    except WorkflowParseError:
        raise
    except (yaml.YAMLError, TypeError, RecursionError, ValueError, OverflowError) as exc:
        raise WorkflowParseError(
            tr(f"Invalid YAML in {file_path}: {exc}", f"YAML inválido em {file_path}: {exc}")
        ) from exc

    if not isinstance(raw_data, dict):
        raise WorkflowParseError(
            tr(
                f"Expected a YAML mapping at the root of {file_path}.",
                f"Estrutura inválida em {file_path}: esperado um mapeamento YAML na raiz.",
            )
        )

    if Path(file_path).name == ".gitlab-ci.yml" or is_circle(file_path):
        spans = {str(key): span_map[id(raw_data), str(key)] for key in raw_data}
        for name, job in raw_data.items():
            if isinstance(job, dict) and "script" in job:
                spans[f"{name}.script"] = span_map[id(job), "script"]
        if is_circle(file_path):
            spans.update(_build_node_spans(raw_data, span_map, tuple(content.splitlines())))
            orbs = raw_data.get("orbs")
            if isinstance(orbs, dict):
                for name in orbs:
                    spans[f"orbs.{name}"] = span_map[id(orbs), str(name)]
        return Workflow(
            file_path=file_path,
            raw=raw_data,
            raw_lines=tuple(content.splitlines()),
            node_spans=spans,
        )

    # PyYAML (YAML 1.1) converte a chave `on:` sem aspas para o booleano `True`.
    # Normalizamos apenas na raiz do workflow, preservando todos os demais booleanos.
    if True in raw_data and "on" not in raw_data:
        raw_on = raw_data.pop(True)
        raw_data["on"] = raw_on
        if (id(raw_data), "True") in line_map:
            line_map[(id(raw_data), "on")] = line_map.pop((id(raw_data), "True"))
        if (id(raw_data), "True") in span_map:
            span_map[(id(raw_data), "on")] = span_map.pop((id(raw_data), "True"))
    else:
        raw_on = raw_data.get("on")

    on_line = line_map.get((id(raw_data), "on"))
    raw_lines = tuple(content.splitlines())
    node_spans = _build_node_spans(raw_data, span_map, raw_lines)

    return Workflow(
        file_path=file_path,
        name=_text(raw_data.get("name")),
        triggers=_parse_triggers(raw_on, on_line, line_map),
        concurrency=_parse_concurrency(raw_data.get("concurrency"), raw_data, line_map),
        jobs=_parse_jobs(raw_data.get("jobs"), line_map),
        raw=raw_data,
        raw_lines=raw_lines,
        node_spans=node_spans,
    )


def parse_workflow_file(path: str | Path) -> Workflow:
    """Parse one bounded workflow file."""
    return read_workflow(path)[0]


def _read_bytes(path: Path) -> bytes:
    """Read a regular file, walking directory descriptors without following symlinks on POSIX."""
    if os.open not in os.supports_dir_fd or not hasattr(os, "O_NOFOLLOW"):
        if any(p.is_symlink() for p in (path, *path.parents)) or not path.is_file():
            raise OSError("Unsafe path")
        with path.open("rb") as stream:
            return stream.read(MAX_WORKFLOW_BYTES + 1)
    parts = path.absolute().parts
    directory = os.open(parts[0], os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts[1:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    finally:
        os.close(directory)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise OSError("Expected regular file")
        return stream.read(MAX_WORKFLOW_BYTES + 1)


def read_workflow(path: str | Path) -> tuple[Workflow, str]:
    """Lê um arquivo YAML com limite efetivo de bytes e retorna Workflow normalizado."""
    file_path = Path(path)
    try:
        raw_bytes = _read_bytes(file_path)
        if len(raw_bytes) > MAX_WORKFLOW_BYTES:
            raise WorkflowParseError(
                tr(
                    f"File exceeds {MAX_WORKFLOW_BYTES} bytes: {file_path}",
                    f"Arquivo excede o limite de {MAX_WORKFLOW_BYTES} bytes: {file_path}",
                )
            )
        content = raw_bytes.decode("utf-8")
    except WorkflowParseError:
        raise
    except (OSError, UnicodeDecodeError) as exc:
        raise WorkflowParseError(
            tr(f"Could not read {file_path}: {exc}", f"Não foi possível ler {file_path}: {exc}")
        ) from exc
    return parse_workflow_text(content, file_path=str(file_path)), content
