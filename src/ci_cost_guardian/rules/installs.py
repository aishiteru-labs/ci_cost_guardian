"""Recognize straightforward project installs without interpreting shell code."""

import re
import shlex
from collections.abc import Iterator

from ci_cost_guardian.i18n import tr
from ci_cost_guardian.models import EvidenceBundle, EvidenceLocation, Finding, Workflow


def commands(script: str) -> Iterator[list[str]]:
    """Tokenize simple commands conservatively, ignoring here documents and quoted prose."""
    if "<<" in script:
        # Here-documents and CircleCI parameters cannot be interpreted safely.
        return
    lex = shlex.shlex(script.replace("\\\n", " "), posix=True, punctuation_chars=";&|")
    lex.commenters = ""
    comment = False
    lex.whitespace += "\r"
    # A newline outside quotes terminates a statement.
    lex.whitespace = lex.whitespace.replace("\n", "")
    lex.wordchars = lex.wordchars.replace("\n", "")
    lex.whitespace_split = False
    lex.wordchars += "@:/.-=+~%*[]${}"
    current = []
    try:
        for token in lex:
            if token == "#":
                comment = True
            if token == "\n":
                comment = False
            if comment:
                continue
            if token == "\n" or re.fullmatch("[;&|]+", token):
                if current:
                    yield current
                    current = []
            else:
                current.append(token)
    except ValueError:
        return
    if current:
        yield current


def installers(script: str) -> Iterator[str]:
    """Return package managers installing project dependencies without a frozen lock."""
    for words in commands(script):
        while words and (
            words[0] in {"sudo", "env", "corepack"} or re.match(r"^[A-Za-z_]\w*=", words[0])
        ):
            words = words[1:]
        if (
            len(words) < 2
            or words[0] not in {"npm", "pnpm", "yarn"}
            or words[1] not in ("install", "i")
        ):
            continue
        flags = words[2:]
        if any(
            v
            in {
                "--immutable",
                "--frozen-lockfile",
                "--immutable=true",
                "--frozen-lockfile=true",
                "--global",
                "-g",
            }
            for v in flags
        ):
            continue
        if any(not v.startswith("-") for v in flags):
            continue
        yield words[0]


def install_finding(wf: Workflow, path: str, script: str) -> Finding | None:
    """Create one location-backed finding per script with concrete validation advice."""
    managers = sorted(set(installers(script)))
    if not managers or path not in wf.node_spans:
        return None
    fixes = {
        "npm": "npm ci",
        "yarn": "yarn install --immutable (Yarn 1: --frozen-lockfile)",
        "pnpm": "pnpm install --frozen-lockfile",
    }
    advice = ", ".join(fixes[x] for x in managers)
    start, end = wf.node_spans[path]
    title = tr(
        "Install does not explicitly enforce the lockfile",
        "Instalação sem exigência explícita do lockfile",
    )
    evidence = f"{', '.join(managers)} · {title}"
    snippet = "\n".join(wf.raw_lines[start - 1 : end])
    assumption = tr(
        "Package manager defaults, configuration and lockfile contents are unknown. No dependency drift was measured.",
        "Configurações, padrões e conteúdo do lockfile são desconhecidos. Nenhuma divergência foi medida.",
    )
    return Finding(
        rule_id="CCG009",
        category="preventive",
        severity="low",
        confidence="medium",
        file_path=wf.file_path,
        location=path,
        line_number=start,
        evidence=evidence,
        title=title,
        explanation=tr(
            "An install may update dependency resolutions when the manifest and lockfile disagree.",
            "A instalação pode alterar as versões resolvidas quando o manifesto diverge do lockfile.",
        ),
        suggestion=tr("With a committed lockfile, consider ", "Com o lockfile versionado, avalie ")
        + advice
        + ".",
        change_risk="safe",
        risk_notes=tr(
            "Strict installs can fail on a stale lockfile.",
            "Um lockfile desatualizado pode interromper a instalação.",
        ),
        validation_steps=(
            tr(
                "Check the package manager version and commit the matching lockfile.",
                "Confira a versão do gerenciador e versione o lockfile correspondente.",
            ),
            tr(
                "Compare a clean install and test run on a branch.",
                "Compare uma instalação limpa e os testes em uma branch.",
            ),
        ),
        evidence_bundle=EvidenceBundle(
            evidence,
            (EvidenceLocation(wf.file_path, path, start, end, snippet),),
            {"managers": managers},
            (assumption,),
        ),
    )


class InstallRule:
    """Check literal run steps in Actions workflows."""

    rule_id = "CCG009"
    description = "Project install lacks explicit lockfile enforcement."

    def evaluate(self, workflow: Workflow) -> list[Finding]:
        """Use original step indices even when the YAML contains null entries."""
        findings = []
        for name, job in workflow.jobs.items():
            steps = job.raw.get("steps")
            if not isinstance(steps, list):
                continue
            for i, step in enumerate(steps):
                if isinstance(step, dict) and isinstance(step.get("run"), str):
                    item = install_finding(workflow, f"jobs.{name}.steps.{i}.run", step["run"])
                    if item:
                        findings.append(item)
        return findings
