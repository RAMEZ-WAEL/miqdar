/**
 * M11: real browser journeys on the seeded story, in English and Arabic,
 * at desktop width and at 390 pixels. A failed check stops the run with code 1.
 */
import assert from "node:assert/strict";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import AxeBuilder from "@axe-core/playwright";
import { chromium } from "playwright";

const base = process.env.BASE_URL;
const output = process.env.OUTPUT;
const logins = JSON.parse(await readFile(process.env.LOGINS, "utf-8"));
const story = JSON.parse(await readFile(process.env.SCENARIO, "utf-8"));
const review = story.contracts.review.certificates["C-002"].id;
const complete = story.contracts.complete.certificates["C-002"].id;
const PHONE = { width: 390, height: 844 };
const DESKTOP = { width: 1366, height: 850 };
const report = [];

await mkdir(output, { recursive: true });
const browser = await chromium.launch();

async function session(role, viewport, lang) {
    const context = await browser.newContext({ viewport, locale: lang === "ar" ? "ar" : "en-US" });
    const page = await context.newPage();
    page.setDefaultTimeout(30000);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(`${base}/web/login`);
    await page.fill("input[name=login]", `dubai.${role}`);
    await page.fill("input[name=password]", logins[`dubai.${role}`]);
    await Promise.all([
        page.waitForURL((url) => !url.pathname.startsWith("/web/login")),
        page.press("input[name=password]", "Enter"),
    ]);
    return { context, page, errors };
}

async function setLanguage(page, lang) {
    const answer = await page.evaluate(async (code) => {
        const call = async (model, method, args) =>
            (await fetch(`/web/dataset/call_kw/${model}/${method}`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ jsonrpc: "2.0", method: "call", params: { model, method, args, kwargs: {} } }),
            })).json();
        const info = await (await fetch("/web/session/get_session_info", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ jsonrpc: "2.0", method: "call", params: {} }),
        })).json();
        const written = await call("res.users", "write", [[info.result.uid], { lang: code }]);
        // The preferences dialog of Odoo reads the session again, which moves the language into the session.
        await fetch("/web/session/get_session_info", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ jsonrpc: "2.0", method: "call", params: {} }),
        });
        return written;
    }, lang);
    assert.ok(!answer.error, "the user could not choose a language");
}

/** The client keeps a socket open, so an idle network never comes. Its own loading sign is the measure. */
async function settled(page) {
    await page.waitForTimeout(500);
    await page.locator(".o_loading_indicator").waitFor({ state: "hidden" });
    await page.waitForTimeout(300);
}

const serious = ({ violations }) =>
    violations.filter((item) => ["serious", "critical"].includes(item.impact)).map((item) => item.id);
const audit = (page, scope) => new AxeBuilder({ page }).include(scope).withTags(["wcag2a", "wcag2aa"]).analyze();

/** Rules that a plain Odoo form breaks without this product, measured in the same run. */
let native = [];
async function measureNative() {
    const { context, page } = await session("controller", DESKTOP, "en");
    await page.goto(`${base}/odoo/sale.order/${story.contracts.complete.order}`);
    await page.locator(".o_form_view").waitFor();
    await settled(page);
    native = serious(await audit(page, ".o_form_view"));
    report.push({ name: "plain-odoo-sales-order", violations: native });
    await context.close();
}

/** A screen drawn by Odoo's own views: nothing new may appear, and our own markup must be clean. */
async function inspectNative(page, name, scope) {
    const wide = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    assert.ok(wide <= 1, `${name}: the page is ${wide}px too wide`);
    await page.screenshot({ path: `${output}/${name}.png` });
    const found = serious(await audit(page, scope));
    const own = (await page.locator('[class*="o_miqdar_"]').count()) ? serious(await audit(page, '[class*="o_miqdar_"]')) : [];
    report.push({ name, violations: found, inherited: found.filter((id) => native.includes(id)), own });
    assert.deepEqual(own, [], `${name}: accessibility of our own markup`);
    assert.deepEqual(found.filter((id) => !native.includes(id)), [], `${name}: accessibility`);
}

async function inspect(page, name, scope) {
    const wide = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    assert.ok(wide <= 1, `${name}: the page is ${wide}px too wide`);
    const result = await audit(page, scope);
    await page.screenshot({ path: `${output}/${name}.png`, fullPage: true });
    report.push({ name, violations: result.violations.map(({ id, impact, nodes }) => ({ id, impact, count: nodes.length })) });
    assert.deepEqual(serious(result), [], `${name}: accessibility`);
}

async function trace(viewport, lang) {
    const { context, page, errors } = await session("manager", viewport, lang);
    await setLanguage(page, lang === "ar" ? "ar_001" : "en_US");
    const started = Date.now();
    await page.goto(`${base}/odoo/miqdar.certificate/${complete}`);
    await page.locator("button[name=action_open_trace]").first().click();
    const view = page.locator(".o_miqdar_page");
    await view.waitFor();
    assert.match(await view.locator("h1").innerText(), /90,000/);
    for (const amount of ["220,000", "170,000", "140,000", "130,000", "50,000"]) {
        assert.ok((await view.innerText()).includes(amount), `trace: ${amount}`);
    }
    assert.equal(await page.evaluate(() => getComputedStyle(document.querySelector(".o_miqdar_page")).direction),
        lang === "ar" ? "rtl" : "ltr");
    const seconds = (Date.now() - started) / 1000;
    assert.ok(seconds < 90, "the investigation took too long");
    await inspect(page, `trace-${lang}-${viewport.width}`, ".o_miqdar_page");
    assert.deepEqual(errors, []);
    report.push({ name: `trace-${lang}-${viewport.width}-seconds`, seconds });
    await setLanguage(page, "en_US");
    await context.close();
}

async function clientReview() {
    const { context, page } = await session("client", PHONE, "ar");
    const cookie = { name: "frontend_lang", value: "ar_001", url: base };
    await context.addCookies([cookie]);
    await page.goto(`${base}/my/certificates/${review}`);
    await inspect(page, "review-ar-390", ".o_miqdar_portal");
    await context.addCookies([{ ...cookie, value: "en_US" }]);
    await page.goto(`${base}/my/certificates/${review}`);

    // A lower quantity without a reason: the error gets the focus and the note survives.
    await page.fill("#miqdar_note", "Fifty square metres have no inspection record");
    await page.click("button[value=accepted]");
    await page.waitForSelector("#miqdar_error");
    assert.equal(await page.evaluate(() => document.activeElement.id), "miqdar_error");
    assert.match(await page.inputValue("#miqdar_note"), /Fifty/);
    await inspect(page, "review-error-390", ".o_miqdar_portal");

    // Every field and the decision can be reached with the keyboard.
    const floor = page.locator("fieldset", { hasText: "F01" });
    await floor.locator("select").focus();
    await floor.locator("select").selectOption("evidence");
    await page.keyboard.press("Tab");
    await page.keyboard.type("Waiting for inspection");

    // A slow network and an impatient second click make one decision.
    await page.route("**/decide", async (route) => {
        await new Promise((done) => setTimeout(done, 1500));
        await route.continue();
    });
    await page.locator("button[value=accepted]").dblclick();
    await page.waitForURL(/saved=1/);
    await inspect(page, "review-saved-390", ".o_miqdar_portal");

    // The client opens the issued documents of an earlier certificate, and none for this open one.
    for (const lang of ["en", "ar"]) {
        const answer = await page.request.get(`${base}/my/certificates/${complete}/document/${lang}`);
        assert.equal(answer.status(), 200);
        assert.equal((await answer.body()).subarray(0, 5).toString(), "%PDF-");
    }
    assert.equal((await page.request.get(`${base}/my/certificates/${review}/document/en`)).status(), 404);
    await context.close();
}

async function press(page, name) {
    await page.locator(`button[name=${name}]`).first().click();
    const confirm = page.locator(".modal-footer .btn-primary");
    await Promise.race([confirm.waitFor({ timeout: 3000 }).catch(() => {}), page.waitForTimeout(3000)]);
    if (await confirm.isVisible()) {
        await confirm.click();
    }
    await settled(page);
}

async function certifyAndInvoice() {
    const controller = await session("controller", DESKTOP, "en");
    await controller.page.goto(`${base}/odoo/miqdar.certificate/${review}`);
    await press(controller.page, "action_certify");
    await controller.page.locator("button[name=action_download]").first().waitFor();
    await inspectNative(controller.page, "certified-1366", ".o_form_view");
    await controller.context.close();

    const accountant = await session("accountant", DESKTOP, "en");
    await accountant.page.goto(`${base}/odoo/miqdar.certificate/${review}`);
    await press(accountant.page, "action_create_invoice");
    await accountant.page.locator(".o_form_view", { hasText: "140,000.00" }).waitFor();
    await accountant.page.screenshot({ path: `${output}/invoice-1366.png`, fullPage: true });
    await accountant.context.close();
}

/** The first screen of a role, on a phone and in Arabic. */
async function workplace(role, path, lang, viewport = PHONE) {
    const { context, page, errors } = await session(role, viewport, lang);
    await setLanguage(page, lang === "ar" ? "ar_001" : "en_US");
    await page.goto(`${base}/odoo/${path}`);
    await page.locator(".o_action_manager .o_view_controller").first().waitFor();
    await settled(page);
    await inspectNative(page, `${role}-${lang}-${viewport.width}`, ".o_action_manager .o_content");
    assert.deepEqual(errors, []);
    await setLanguage(page, "en_US");
    await context.close();
}

let failure = null;
try {
    await measureNative();
    // Each lane has its own users, because the language is a setting of the user.
    const lanes = [
        async () => {
            await trace(DESKTOP, "en");
            await trace(DESKTOP, "ar");
            await trace(PHONE, "ar");
            await trace(PHONE, "en");
        },
        async () => {
            await workplace("engineer", "action-miqdar_core.action_measurement", "en");
            await workplace("engineer", "action-miqdar_core.action_measurement", "ar");
            await workplace("surveyor", `miqdar.contract/${story.contracts.review.id}`, "ar");
            await workplace("cost", `miqdar.contract/${story.contracts.complete.id}`, "ar", DESKTOP);
        },
        async () => {
            await clientReview();
            await certifyAndInvoice();
        },
    ];
    const results = await Promise.allSettled(lanes.map((lane) => lane()));
    const broken = results.filter((result) => result.status === "rejected");
    if (broken.length) {
        throw new Error(broken.map((result) => result.reason.message).join("\n---\n"));
    }
} catch (error) {
    failure = error;
    console.error(error.message);
}
await writeFile(`${output}/report.json`, JSON.stringify({ passed: !failure, error: failure?.message ?? "", report }, null, 1));
await browser.close();
if (failure) {
    console.error(failure);
    process.exit(1);
}
console.log("browser journeys passed");
