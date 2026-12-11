import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";

async function signIn(page: Page, next = "/dashboard", user?: string) {
  await page.goto(`/login?next=${encodeURIComponent(next)}`);
  if (user) await page.getByRole("radio", { name: new RegExp(user) }).check();
  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await page.waitForURL(`**${next}`);
}

async function expectNoSeriousA11yViolations(page: Page) {
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"]).analyze();
  const serious = results.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
  expect(serious.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`)).toEqual([]);
}

test("landing page renders the brand promise and is accessible", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("answered with evidence");
  await expectNoSeriousA11yViolations(page);
});

test("protected routes redirect to sign-in", async ({ page }) => {
  await page.goto("/dashboard");
  await expect(page).toHaveURL(/\/login\?next=%2Fdashboard/);
});

test("BFF rejects unauthenticated API calls with problem+json", async ({ request }) => {
  const res = await request.get("/api/v1/questionnaires");
  expect(res.status()).toBe(401);
  expect(res.headers()["content-type"]).toContain("application/problem+json");
});

for (const path of ["/dashboard", "/questionnaires", "/library/documents", "/library/answers", "/connectors", "/settings", "/playground"]) {
  test(`${path} renders for a signed-in user and is accessible`, async ({ page }) => {
    await signIn(page, path);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expectNoSeriousA11yViolations(page);
  });
}

test("reviewer can approve an answer from the questionnaire workspace", async ({ page }) => {
  await signIn(page, "/questionnaires/q-meridian");
  await page.getByRole("button", { name: /DSP!D8/ }).click();
  const panel = page.locator("article", { has: page.locator("#answer-title") });
  await expect(panel.locator("#answer-title")).toContainText("encrypted at rest");
  const approve = panel.getByRole("button", { name: "Approve", exact: true });
  if (await approve.isEnabled()) await approve.click();
  await expect(panel.getByRole("button", { name: "Approved", exact: true })).toBeDisabled();
  await expectNoSeriousA11yViolations(page);
});

test("selecting a citation shows the highlighted source passage", async ({ page }) => {
  await signIn(page, "/questionnaires/q-meridian");
  await page.getByRole("button", { name: /IAM!D14/ }).click();
  await page.getByRole("button", { name: /\[2\].*SOC 2 Type II Report/ }).click();
  const source = page.getByRole("complementary", { name: "Source" });
  await expect(source.locator("mark")).toContainText("MFA was enforced for all in-scope users");
});

test("knowledge manager uploads, edits, finds and deletes a document", async ({ page }) => {
  const unique = `Vendor Management Policy ${Date.now()}`;
  const body = `# ${unique}\n\n## Due diligence\n\nEvery new supplier completes a zephyr-grade security review before contract signature.\n`;
  await signIn(page, "/library/documents");

  await page.getByRole("button", { name: "Upload documents" }).click();
  const form = page.getByRole("region", { name: "Upload a document" });
  await form.getByLabel("File").setInputFiles({ name: "vendor-policy.md", mimeType: "text/markdown", buffer: Buffer.from(body) });
  await form.getByLabel("Title").fill(unique);
  // Submitting without an access group is refused client-side.
  await form.getByRole("button", { name: "Upload and index" }).click();
  await expect(form.getByRole("alert")).toHaveText("Choose at least one access group.");
  await form.getByRole("checkbox", { name: /^all/ }).check();
  await expectNoSeriousA11yViolations(page);
  await form.getByRole("button", { name: "Upload and index" }).click();

  const row = page.getByRole("row", { name: new RegExp(unique) });
  await expect(row).toBeVisible();
  // The page polls while ingestion runs; the mock pipeline finishes in about three seconds.
  await expect(row.getByText("Indexed", { exact: true })).toBeVisible({ timeout: 15_000 });

  await row.getByRole("button", { name: `Edit access for ${unique}` }).click();
  const editor = page.getByRole("form", { name: `Edit ${unique}` });
  await editor.getByLabel("Classification").selectOption("nda");
  await editor.getByRole("button", { name: "Save changes" }).click();
  await expect(editor).toBeHidden();
  await expect(row).toContainText("Classification: NDA");

  await page.goto("/playground");
  await page.getByRole("textbox", { name: "Question" }).fill("zephyr-grade supplier review");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  const results = page.getByRole("list", { name: "Search results" });
  await expect(results.getByRole("button").first()).toContainText(unique);
  await expect(page.getByRole("complementary", { name: "Passage" }).locator("mark").first()).toBeVisible();

  await page.goto("/library/documents");
  await row.getByRole("button", { name: `Delete ${unique}` }).click();
  await row.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(page.getByRole("row", { name: new RegExp(unique) })).toHaveCount(0, { timeout: 15_000 });
});

test("editors cannot upload or change documents", async ({ page }) => {
  await signIn(page, "/library/documents", "Daniel Okafor");
  await expect(page.getByRole("button", { name: "Upload documents" })).toBeDisabled();
  await expect(page.getByRole("button", { name: /^Edit access/ })).toHaveCount(0);
  // Restricted HR material is not shared with Daniel's groups.
  await expect(page.getByRole("row", { name: /People Security/ })).toHaveCount(0);
});

test("search playground retrieves cited passages with access rules applied", async ({ page }) => {
  await signIn(page, "/playground");
  await page.getByRole("button", { name: "Is customer data encrypted at rest?" }).click();
  const results = page.getByRole("list", { name: "Search results" });
  await expect(results.getByRole("button").first()).toContainText("Cryptography & Key Management Standard");
  const passage = page.getByRole("complementary", { name: "Passage" });
  await expect(passage.locator("blockquote")).toContainText("AES-256");
  await expect(page.getByRole("status").filter({ hasText: "candidates" })).toBeVisible();

  await page.getByRole("textbox", { name: "Question" }).fill("background checks screening");
  await page.getByRole("switch", { name: "Questionnaire preview" }).click();
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(page.getByText("No passages matched")).toBeVisible();
  await expectNoSeriousA11yViolations(page);
});
