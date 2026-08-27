import { webkit, devices } from "playwright";

const URL = "https://fuel.informededucation.com/";
const iphone = devices["iPhone 14"];

const browser = await webkit.launch();
const ctx = await browser.newContext({ ...iphone, ignoreHTTPSErrors: true });
const page = await ctx.newPage();

const errors = [];
page.on("pageerror", e => errors.push(`pageerror: ${e.message}`));
page.on("console", msg => { if (msg.type() === "error") errors.push(`console.error: ${msg.text()}`); });

await page.goto(URL, { waitUntil: "load" });
await page.waitForTimeout(1500);

const initial = await page.evaluate(() => {
  const s = document.getElementById("sidebar");
  return {
    width: window.innerWidth,
    sidebarDisplay: getComputedStyle(s).display,
    showMobilePanelDefined: typeof showMobilePanel,
  };
});
console.log("INITIAL:", JSON.stringify(initial));

await page.tap("#tab-optimize");
await page.waitForTimeout(500);
const afterOptimize = await page.evaluate(() => {
  const s = document.getElementById("sidebar");
  const cs = getComputedStyle(s);
  const rect = s.getBoundingClientRect();
  return {
    display: cs.display,
    visibility: cs.visibility,
    opacity: cs.opacity,
    position: cs.position,
    zIndex: cs.zIndex,
    top: cs.top, left: cs.left, right: cs.right, bottom: cs.bottom,
    inset: cs.inset,
    rect: { x: rect.x, y: rect.y, w: rect.width, h: rect.height },
    mobileOpen: s.classList.contains("mobile-open"),
    cls: s.className,
  };
});
console.log("AFTER tap OPTIMIZE:", JSON.stringify(afterOptimize, null, 2));

await page.screenshot({ path: "C:/Users/David/OneDrive/Documents/Claude/Projects/petrolprice/tests/webkit_after.png" });

if (errors.length) console.log("ERRORS:", errors);
else console.log("(no JS errors)");

await browser.close();
