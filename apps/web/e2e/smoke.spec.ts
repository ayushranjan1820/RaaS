import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";

async function signIn(page: Page, next = "/dashboard") {
  await page.goto(`/login?next=${encodeURIComponent(next)}`);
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

for (const path of ["/dashboard", "/questionnaires", "/library/documents", "/library/answers", "/connectors", "/settings"]) {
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
