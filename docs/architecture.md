# CI Cost Guardian v0.2 — Arquitetura Técnica

## Pipeline de Execução

1. **Workflow Parser (`parser.py`)**: Lê arquivos `.yml`/`.yaml` com limite de 2 MiB, suporte a merge keys (`<<`), rejeição explícita de chaves duplicadas e normalização de `on: true` (PyYAML 1.1).
2. **Context Engine (`context.py`)**: Constrói `WorkflowContext` e `RepositoryContext` recursivamente congelados (`frozen=True`, `tuple`, `MappingProxyType`) sem mutar os workflows originais.
3. **Waste Analyzer (`analyzers/waste.py`)**: Executa regras locais v0.1 (`Rule`) e contextuais v0.2 (`ContextualRule`).
4. **Risk Analyzer (`analyzers/risk.py`)**: Avalia `change_risk` (`safe`, `moderate`, `high`), `risk_notes`, `expected_impact` e `validation_steps` conforme presença de deploys, `environment:`, branches protegidas e *Required Status Checks*.
5. **Evidence & Recommendation Engine (`evidence.py`)**: Anexa `EvidenceBundle` com `EvidenceLocation` (trecho literal de `raw_lines`, sem invenção), `derived_facts` e `assumptions`.
6. **Reporters (`reporter.py`) & CLI (`cli.py`)**: Serializam `AnalysisReport` em texto de terminal ou JSON mantendo retrocompatibilidade integral com a v0.1.
