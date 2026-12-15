# Consumo e cobrança do GitHub Actions

A análise padrão é local. A execução com histórico faz somente GET por HTTPS em api.github.com. O alvo local continua sendo analisado independentemente do repositório escolhido para o histórico. Confira se os dois correspondem ao mesmo projeto.

## Como executar

Instale com Python 3.11 ou superior e `python3 -m pip install -e .`. Para desenvolvimento, use `python3 -m pip install -e ".[dev]"`. Configure GITHUB_TOKEN no ambiente por um gerenciador de segredos. A CLI não recebe tokens por argumento. O construtor GitHubActionsProvider também aceita o token em memória. A coleta não grava credenciais nem respostas em disco.

```bash
ci-cost-guardian . --format json
ci-cost-guardian . --with-usage --repo OWNER/REPO --since 2026-11-01 --until 2026-12-01
ci-cost-guardian . --with-usage --repo OWNER/REPO --since 2026-11-01 --until 2026-12-01 --billing-scope organization --format json
ci-cost-guardian . --with-usage --repo OWNER/REPO --since 2026-11-01 --until 2026-12-01 --billing-scope enterprise --billing-account ENTERPRISE --allowance-usd 5.00 --credits 1.50
```

Em repositórios privados, conceda leitura de Actions. A leitura de faturamento depende da conta, das permissões administrativas e da disponibilidade da plataforma de cobrança. Uma credencial com acesso aos jobs pode receber 403 em Billing. Use user ou organization para o proprietário, ou enterprise com o identificador da empresa. A conta pode retornar dados de vários repositórios. Somente itens atribuíveis ao alvo aparecem no relatório. Evite publicar a saída sem revisar nomes e identificadores.

## Leitura do relatório

O JSON original mantém as seis chaves de análise estática. Com histórico, a chave adicional cost_analysis contém os campos a seguir. Valores Decimal são strings decimais e horários usam UTC com sufixo Z.

- observed agrupa tentativas por run_id e run_attempt. Os jobs são identificados também pelo job_id. Tentativas repetidas contam uma vez. completed_runs exclui cancelamentos. total_jobs conta intervalos medidos, incluindo jobs cancelados com início e fim válidos. Jobs pulados não entram. O intervalo entre o primeiro início e o último término de cada tentativa inclui lacunas. A soma dos intervalos dos jobs preserva o paralelismo. Por exemplo, dois jobs simultâneos de 61 segundos geram 61 segundos de parede, 122 segundos de execução e quatro minutos arredondados.
- estimated projeta a preço de lista conforme o início UTC de cada job. O cenário padrão é privado. Use --public para excluir runners padrão de um repositório público. Runners próprios ficam fora do preço de computação do GitHub. O tempo deles continua no histórico. O catálogo usa SKUs reconhecidos para larger runners e suporta multiplicador de preço explícito por tarifa. A tarifa publicada por SKU já inclui o preço do SO. Labels personalizados podem exigir mapeamento e não recebem tarifa por aproximação.
- billed soma diretamente grossAmount, discountAmount e netAmount por campo, apenas para Actions em minutos. Não inclui armazenamento, impostos ou outros produtos. Nenhum valor de cobrança é calculado a partir de duração ou preço unitário. Sem comprovação de pagamento, effective_paid_amount fica null. Ausência de linhas atribuíveis resulta em unavailable. Linhas incompletas ou duplicatas ambíguas tornam os subtotais parciais. Para automação, exija status available. Sem --billing-scope o campo billed é null.
- divergences registra arredondamento, paralelismo, cancelamentos, descontos, lacunas e diferenças numéricas quando comparáveis. Uma diferença residual não identifica por si só a causa. Os códigos de saída 0, 1 e 2 continuam vinculados à CLI e à análise estática. A indisponibilidade do histórico não apaga achados.

## Preços e franquias

O catálogo github-actions-2026.01-v1 cobre a série padrão Linux x64, Windows x64 e macOS desde janeiro de 2025 e aplica a nova tabela a partir de janeiro de 2026. SKUs adicionais têm cobertura a partir da tabela de 2026. Cada tarifa permanece vigente até a próxima entrada do mesmo SKU. Consulte estimated.evidence.metadata.lines para conferir SKU, vigência, tarifa, multiplicador e quantidade. O catálogo é um retrato local sem atualização automática. Verifique o preço aplicável ao período antes de decisões financeiras.

Informe apenas saldos reservados para a janela. --allowance-usd desconta a franquia de computação disponível, inclusive em runners maiores se o plano permitir. --allowance-minutes simula a política legada com pesos 1, 2 e 10 para Linux, Windows e macOS. Essa alternativa exclui runners maiores da franquia em minutos. As modalidades são mutuamente exclusivas. --credits é aplicado depois e limitado ao saldo. Não há renovação automática nem acesso ao saldo compartilhado de outros serviços. Se faltar uma tarifa ou um intervalo necessário, o total projetado fica null. O subtotal conhecido permanece na evidência.

## Cobertura e falhas

A janela é fechada no início e aberta no fim. Datas simples representam meia-noite UTC. Timestamps exigem fuso. Billing exige dias UTC completos e usa consultas mensais com filtro local. O histórico considera runs criadas na janela e tentativas e jobs iniciados nela. A duração de um job que atravessa o fim é contada integralmente. Reruns de execuções criadas antes do início podem faltar. O GitHub pode contabilizar esses eventos em dias diferentes.

O cliente solicita até 100 registros por página de Actions, por padrão dez páginas por listagem e 500 requisições por instância. Use --max-pages de 1 a 100. O limite de 1.000 runs de uma busca filtrada é sinalizado. Reduza o intervalo se a coleta ficar truncada. O cliente usa timeout de 15 segundos por operação de rede, uma repetição para falha de transporte ou 5xx, e interrompe a coleta sob limite ou Retry-After. Reinicie após a espera indicada. Redirecionamentos são bloqueados. Um erro no endpoint legado de timing não substitui nem duplica os intervalos dos jobs. Uma resposta resumida sem atribuição por repositório não é rateada.

## Verificação e fontes

A suíte usa fixtures e bloqueia acesso de rede. Após instalar os extras de desenvolvimento, execute os comandos abaixo na raiz.

```bash
python3 -m ruff check .
python3 -m pytest -v
python3 benchmarks/run_benchmark.py
```

- [Preços por SKU e arredondamento](https://docs.github.com/en/billing/reference/actions-runner-pricing)
- [Mudança de janeiro de 2026](https://github.com/github/roadmap/issues/1196)
- [Franquias e faturamento](https://docs.github.com/en/billing/concepts/product-billing/github-actions)
- [API de execuções](https://docs.github.com/en/rest/actions/workflow-runs)
- [API de jobs](https://docs.github.com/en/rest/actions/workflow-jobs)
- [API de uso faturado](https://docs.github.com/en/rest/billing/usage)
