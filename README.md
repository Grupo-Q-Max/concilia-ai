# Concilia AI

Aplicação de conciliação contábil e bancária, auditoria de documentos e geração de mapas de balancete. O FastAPI serve a API e o frontend estático compilado com Next.js. O motor local usa regras determinísticas, valores monetários decimais e OCR em CPU para PDFs escaneados e imagens.

## Executar localmente

Use **Python 3.12** e **Node.js 22 ou superior**. As configurações padrão usam SQLite e escutam apenas em loopback.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Push-Location backend
..\.venv\Scripts\python.exe -m app.admin --email admin@example.test --name "Administrador"
Pop-Location
.\.venv\Scripts\python.exe run_system.py --build
```

Abra [http://127.0.0.1:8000](http://127.0.0.1:8000). Após compilar a interface, use `start.bat` ou `python run_system.py` com o Python do ambiente virtual. No Linux, o script `startup.sh` serve a interface já compilada e a API.

O provisionamento solicita uma senha de pelo menos 12 caracteres. Para recuperar um administrador existente, use `python -m app.admin --email SEU_EMAIL --reset` a partir de `backend`. A recuperação preserva o identificador do usuário e seus documentos. As contas administrativas criadas pela versão anterior com formato de senha legado exigem essa redefinição. Tokens antigos expiram, e uma troca de senha revoga os tokens da conta.

Para desenvolvimento do frontend em modo interativo, rode `npm run dev` em `frontend` e configure `NEXT_PUBLIC_API_URL=http://localhost:8000/api` para o backend local. No build de produção, a API usa o mesmo endereço da interface.

## Configuração e implantação

- Copie `.env.example` para `.env` para mudar a configuração local. Use `DB_TYPE=mysql` com os dados de conexão ou `DB_TYPE=postgresql` com `DATABASE_URL`. Em produção, configure TLS para a conexão com o banco.
- Configure **`SECRET_KEY` com uma chave aleatória e exclusiva** antes de iniciar a nova versão em produção. Troque qualquer configuração baseada na chave padrão antiga. Se uma chave de provedor de IA foi salva nas configurações antigas, rotacione-a no provedor.
- Use armazenamento persistente para `CONCILIA_DATA_DIR`. No Azure App Service, o padrão é `/home/data`. No Docker, monte um volume em `/data` e forneça `SECRET_KEY` como variável de ambiente. Para provisionar no contêiner em execução, rode `docker exec -it <contêiner> python -m app.admin --email SEU_EMAIL --name "Administrador"`.
- No Azure, use `sh startup.sh` como comando de inicialização. O endpoint `/api/health` retorna HTTP 503 se a conexão com o banco falhar.
- Defina `ALLOWED_HOSTS` para domínios próprios. Entre rotas protegidas, use o cabeçalho `Authorization: Bearer <token>`. Configurações globais exigem perfil administrativo para edição.
- Os documentos e resultados têm retenção padrão de três dias. O usuário pode prorrogar antes do vencimento. A manutenção executa a cada 15 minutos e remove as origens dos razões excluídos ou expirados. Exporte os resultados que precisem ser arquivados antes de vencer.

## Importação e conferência

Importe um Razão por conta contábil. Se a exportação do sistema de origem incluir várias contas na mesma planilha, gere um arquivo separado para cada uma.

Para agregar competências, inclua razões do mesmo CNPJ, mesma conta e períodos consecutivos. O saldo de encerramento de um arquivo precisa coincidir com o saldo de abertura do seguinte. Na consolidação de filiais, use CNPJs distintos com a mesma raiz, conta e período. As baixas e sugestões ficam restritas ao CNPJ de origem.

Na conciliação bancária, confira o extrato e o razão de origem. O sistema indica separadamente divergência de saldo e pendências de lançamentos. Valores e datas ambíguos vão para conferência. Nos arquivos escaneados, confirme a leitura do OCR antes de fechar. Um saldo que o sistema não conseguiu identificar aparece como pendência de conferência.

No **Condomínio**, os créditos de cobrança como `Mov Tit Cob Disp` são comparados com os recebimentos do mesmo dia e preservam cada item da composição na tela e no Excel. Uma composição ausente ou ambígua fica pendente para conferência.

Em **Lançamentos Folha**, anexe o relatório de movimentos e o relatório com `DPTO` e `EMPREGADO` ou `MATRÍCULA`. Corrija os vínculos pendentes antes de gerar o resumo por tipo de evento e departamento. O Excel inclui os proventos, descontos, totais por departamento e os informativos em aba separada. É possível preencher as contas de débito e crédito antes da exportação.

O upload aceita até 50 MB por arquivo, 24 arquivos por lote e 128 MB por requisição. Arquivos maiores precisam ser divididos. Use arquivos sintéticos ou anonimizados ao reportar erros.

## Testes

Com as dependências de execução instaladas, rode a suíte do backend em um banco temporário:

```sh
python -m pip install httpx==0.28.1
cd backend
python -m unittest discover -s tests -t .
```

No frontend, use `npm ci`, `npm run typecheck` e `npm run build`. Com o Python do backend no PATH, use `npx playwright install chromium` e `npm run test:e2e` para testar a aplicação compilada com um banco SQLite descartável. O GitHub Actions roda esses testes, verifica o backend em Linux e Windows e testa a imagem Docker, o SQLite, o MySQL e o PostgreSQL. O deploy em Azure só ocorre no ramo principal após as verificações.

Para investigar um HTTP 404 no carregamento do Razão, procure a referência mostrada na tela nas linhas `ledger_read_404` do App Service Log stream. O log registra a seção consultada e indica se o documento foi encontrado como expirado ou ausente.

Para atualizar o lock Python após alterar `backend/requirements.in`:

```sh
uv pip compile backend/requirements.in --python-version 3.12 --universal --output-file backend/requirements.txt
```
