import { expect, test, type Page } from "@playwright/test";
import path from "node:path";

const fixtures = path.resolve(__dirname, "../../backend/tests/fixtures");

async function login(page: Page) {
  await page.goto("/");
  await page.locator('input[type="email"]').fill("teste@example.test");
  await page.locator('input[type="password"]').fill("senha-exclusiva-do-banco-sintetico");
  await page.getByRole("button", { name: "Entrar no Sistema" }).click();
  await expect(page.getByTitle("Importar novo Razão Contábil")).toBeVisible();
}

async function importLedger(page: Page, filename: string) {
  await page.getByTitle("Importar novo Razão Contábil").click();
  const dialog = page.getByRole("dialog", { name: "Importar Razão Contábil" });
  await dialog.locator('input[type="file"]').setInputFiles(path.join(fixtures, filename));
  await dialog.getByRole("button", { name: "Analisar planilha" }).click();
  await dialog.getByRole("button", { name: "Validar contabilidade" }).click();
  await dialog.getByRole("button", { name: "Confirmar e conciliar" }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByLabel("Documento selecionado").locator("option:checked")).toContainText(filename);
}

test("fecha o mês e reimporta a composição no mês seguinte", async ({ page }) => {
  await login(page);
  let transientFailures = 0;
  await page.route("**/api/reconciliation/*/divergences", async (route) => {
    if (transientFailures === 3) {
      await route.continue();
      return;
    }
    transientFailures += 1;
    await route.fulfill({ status: 404, json: { detail: "Falha temporária simulada." } });
  });
  await importLedger(page, "razao-outubro.csv");
  await page.getByRole("button", { name: /^Conciliador\b/ }).click();
  await page.getByRole("button", { name: /^Notas Conciliadas\b/ }).click();
  await expect(page.getByRole("row").filter({ hasText: "100011" })).toBeVisible();
  expect(transientFailures).toBe(3);

  await page.getByRole("button", { name: "Central" }).click();
  await expect(page.getByText("Composição matematicamente exata")).toBeVisible();
  const downloaded = page.waitForEvent("download");
  await page.getByRole("button", { name: "Exportar Composição (.xlsx)" }).click();
  const download = await downloaded;
  const exportedPath = test.info().outputPath(download.suggestedFilename());
  await download.saveAs(exportedPath);

  await importLedger(page, "razao-novembro.csv");
  const central = page.getByRole("button", { name: "Central", exact: true });
  if (!await central.isVisible()) await page.getByRole("button", { name: /^Conciliador\b/ }).click();
  await central.click();
  await page.getByRole("button", { name: "Saldo Anterior (Importação)" }).click();
  await page.getByRole("button", { name: "Selecionar Planilha de Saldo Anterior" }).click();
  await page.locator('main input[type="file"]').setInputFiles(exportedPath);
  await expect(page.getByText(/Aba Composicao/)).toBeVisible();
  await page.getByRole("button", { name: "Avançar para validação" }).click();
  await expect(page.getByText("Validação do Saldo Anterior Concluída com Sucesso!")).toBeVisible();
  const difference = page.getByText("Diferença", { exact: true }).locator("..");
  await expect(difference.getByText("R$ 0,00")).toBeVisible();
  await expect(page.getByRole("row").filter({ hasText: "100012" })).toBeVisible();
  await page.getByRole("button", { name: "Confirmar e Conciliar Saldo Anterior" }).click();
  await expect(page.getByRole("button", { name: "Confirmar e Conciliar Saldo Anterior" })).toBeHidden();
  await expect(page.getByText("Planilha de Saldo Anterior importada e mapeada com sucesso!")).toBeVisible();
});

test("seleciona contas do mesmo Razão e compara a competência", async ({ page }) => {
  await login(page);
  await importLedger(page, "razao-outubro.csv");
  await page.getByTitle("Importar novo Razão Contábil").click();
  const dialog = page.getByRole("dialog", { name: "Importar Razão Contábil" });
  await dialog.locator('input[type="file"]').setInputFiles(path.join(fixtures, "razao-multicontas.csv"));
  await dialog.getByRole("button", { name: "Analisar planilha" }).click();
  await expect(dialog.getByRole("row", { name: /1\.1\.20\.200\.000/ })).toContainText("Sem movimento");
  await dialog.getByRole("checkbox", { name: "1.1.20.100.000", exact: true }).uncheck();
  await dialog.getByRole("button", { name: "Importar 2 contas" }).click();
  await expect(dialog).toBeHidden();

  const selected = page.getByLabel("Documento selecionado");
  await expect(selected.locator("option:checked")).toContainText("2.1.30.100.000 · razao-multicontas.csv");
  await expect(selected.locator("option").filter({ hasText: "1.1.20.100.000 · razao-multicontas.csv" })).toHaveCount(0);
  await expect(selected.locator("option").filter({ hasText: "1.1.20.200.000 · razao-multicontas.csv" })).toHaveCount(1);
  const closing = page.getByRole("region", { name: "Fechamento da competência" });
  await expect(closing.getByRole("heading", { name: "Comparação desta conta com 10/2026" })).toBeVisible();
  const newInvoice = closing.getByText(/NF 100013/);
  await newInvoice.click();
  await expect(closing.getByText(/NOTA FISCAL 100013 FORNECEDOR GAMA/).last()).toBeVisible();
  await closing.getByRole("button", { name: "Abrir folha da competência" }).click();
  await expect(page.getByLabel("CNPJ da folha")).toHaveValue("10001000000100");
  await expect(page.getByLabel("Competência da folha")).toHaveValue("2026-11");
});

test("reaproveita um departamento confirmado na próxima folha", async ({ page }) => {
  await login(page);
  await page.getByRole("button", { name: "Lançamentos Folha" }).click();
  await page.getByLabel("CNPJ da folha").fill("20001000000100");
  await page.getByLabel("Competência da folha").fill("2026-10");
  const source = {
    name: "movimentos.csv", mimeType: "text/csv",
    buffer: Buffer.from("Matrícula;Nome;Valor calculado;Tipo\n12 - Evento padrão;;;\n2;Funcionário B;40,00;P\n"),
  };
  await page.getByLabel("Movimentos da folha", { exact: true }).setInputFiles(source);
  await page.getByRole("button", { name: "Conferir departamentos" }).click();
  await page.getByLabel("Departamento de Funcionário B", { exact: true }).fill("Atendimento");
  await page.getByRole("button", { name: "Confirmar 1 vínculo(s) para reutilizar" }).click();
  await expect(page.getByText("1 vínculo(s) confirmado(s) para esta competência e as seguintes.")).toBeVisible();
  await page.getByLabel("Competência da folha").fill("2026-11");
  await page.getByRole("button", { name: "Conferir departamentos" }).click();
  await expect(page.getByRole("region", { name: "Movimentos da folha" }).getByRole("cell", { name: "Atendimento" }).first()).toBeVisible();
});
