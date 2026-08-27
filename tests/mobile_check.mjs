import { chromium, devices, webkit } from "playwright";

const URL = process.env.URL || "https://fuel.informededucation.com/?start=WD17+4NZ&end=BN8+4PU&detour=10&litres=40&mpg=45&fuel=E10&v=2";
const iphone = devices["iPhone 14"];

const browser = await chromium.launch();
const ctx = await browser.newContext({ ...iphone, ignoreHTTPSErrors: true });
const page = await ctx.newPage();

const errors = [];
page.on("pageerror", e => errors.push(`pageerror: ${e.message}`));
page.on("console", msg => { if (msg.type() === "error" || msg.type() === "warning") errors.push(`console.${msg.type()}: ${msg.text()}`); });

console.log("Navigating to:", URL);
await page.goto(URL, { waitUntil: "load" });

// Wait a bit for the auto-search to complete
await page.waitForTimeout(8000);

const state = await page.evaluate(() => {
  const s = document.getElementById("sidebar");
  const cs = getComputedStyle(s);
  const mfv = document.getElementById("mobile-form-view");
  const mrv = document.getElementById("mobile-results-view");
  const mList = document.getElementById("mobile-results-list");
  return {
    width: window.innerWidth,
    isMobile: window.innerWidth < 768,
    sidebarDisplay: cs.display,
    sidebarPosition: cs.position,
    sidebarZIndex: cs.zIndex,
    sidebarClasses: s.className,
    sidebarHasMobileOpen: s.classList.contains("mobile-open"),
    sidebarHasResults: s.classList.contains("has-results"),
    mobileFormViewDisplay: mfv ? getComputedStyle(mfv).display : "(missing)",
    mobileResultsViewDisplay: mrv ? getComputedStyle(mrv).display : "(missing)",
    mobileResultsCount: mList ? mList.children.length : 0,
  };
});
console.log("AFTER auto-search wait:", JSON.stringify(state, null, 2));

// Try tapping OPTIMIZE
await page.click("#tab-optimize");
await page.waitForTimeout(400);
const after = await page.evaluate(() => {
  const s = document.getElementById("sidebar");
  return {
    sidebarDisplay: getComputedStyle(s).display,
    hasMobileOpen: s.classList.contains("mobile-open"),
    hasResults: s.classList.contains("has-results"),
  };
});
console.log("AFTER tap OPTIMIZE:", JSON.stringify(after));

if (errors.length) console.log("ERRORS:", errors);
else console.log("(no JS errors)");

await page.screenshot({ path: "/tmp/mobile_state.png", fullPage: false });
console.log("Screenshot: /tmp/mobile_state.png");

await browser.close();
