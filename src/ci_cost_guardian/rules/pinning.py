"""Check literal external references without resolving them on the network."""

import re
from pathlib import Path

from ci_cost_guardian.i18n import tr
from ci_cost_guardian.models import Finding, Workflow

_EXTERNAL = re.compile(r"(?:(https?://[^/\s]+)/)?([\w.-]+)/[\w./-]+@([^\s@{}$]+)")


class ActionPinRule:
    """Check literal uses declarations against a known checkout identity."""

    def __init__(self, repository: str | None = None) -> None:
        """Accept only an explicit owner/repository for local workflow detection."""
        self.repository = (repository or "").casefold()

    rule_id = "CCG008"
    description = "External action or reusable workflow uses a mutable reference."

    def evaluate(self, workflow: Workflow) -> list[Finding]:
        """Return findings without resolving external refs."""
        results = []
        github = not {".gitea", ".forgejo"}.intersection(Path(workflow.file_path).parts)
        for job in workflow.jobs.values():
            base = f"jobs.{job.id}"
            refs = [(base, job.uses)]
            steps = job.raw.get("steps")
            if isinstance(steps, list):
                refs.extend(
                    (f"{base}.steps.{i}", step.get("uses"))
                    for i, step in enumerate(steps)
                    if isinstance(step, dict)
                )
            else:
                refs.extend((f"{base}.steps.{i}", step.uses) for i, step in enumerate(job.steps))
            for prefix, uses in refs:
                if not isinstance(uses, str) or uses.startswith(("./", "../", "docker://")):
                    continue
                match = _EXTERNAL.fullmatch(uses)
                if not match:
                    continue
                host, owner, ref = match.groups()
                if (
                    github
                    and host in (None, "https://github.com")
                    and owner.lower() in {"actions", "github"}
                ):
                    continue
                # A checkout identity applies only to native reusable workflow calls.
                if (
                    prefix == base
                    and not host
                    and uses.partition("@")[0].casefold().startswith(self.repository + "/.")
                    and re.fullmatch(
                        r"[^/]+/[^/]+/\.(github|gitea|forgejo)/workflows/[^/]+\.ya?ml",
                        uses.partition("@")[0],
                    )
                ):
                    continue
                if re.fullmatch("[a-fA-F0-9]{40}", ref):
                    continue
                path = prefix + ".uses"
                results.append(
                    Finding(
                        rule_id=self.rule_id,
                        category="config_verifiable",
                        severity="low",
                        confidence="high",
                        file_path=workflow.file_path,
                        location=path,
                        line_number=workflow.node_spans.get(path, (job.line_number, None))[0],
                        change_risk="moderate",
                        evidence=f"uses: {uses}",
                        title=tr(
                            f"Mutable action reference: {uses}",
                            f"Referência mutável de action: {uses}",
                        ),
                        explanation=tr(
                            "A tag or branch can point to different code on the next run.",
                            "Uma tag ou branch pode apontar para outro código na próxima execução.",
                        ),
                        suggestion=tr(
                            "Pin the reviewed upstream revision to its full 40-character commit SHA.",
                            "Fixe a revisão conferida na origem pelo SHA completo de 40 caracteres.",
                        ),
                        expected_impact=tr(
                            "Keeps the referenced code reproducible.",
                            "Mantém o código referenciado reproduzível.",
                        ),
                        risk_notes=tr(
                            "Pinned revisions need explicit updates for fixes.",
                            "Revisões fixadas exigem atualizações explícitas para receber correções.",
                        ),
                        validation_steps=(
                            tr(
                                "Verify the commit belongs to the intended upstream release.",
                                "Confira se o commit pertence à versão oficial desejada.",
                            ),
                            tr(
                                "Compare a test run and schedule dependency updates.",
                                "Compare uma execução de teste e programe atualizações de dependências.",
                            ),
                        ),
                    )
                )
        return results
