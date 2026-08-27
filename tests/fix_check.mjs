import { webkit, devices } from "playwright";
const browser = await webkit.launch();
const ctx = await browser.newContext({ ...devices["iPhone 14"] });
const page = await ctx.newPage();

await page.goto("https://fuel.informededucation.com/", { waitUntil: "networkidle" });

// Inject the candidate fix: contain leaflet's z-indexes inside the map container
await page.addStyleTag({ content: `
  #map { isolation: isolate; }
` });

await page.waitForTimeout(800);
await page.tap("#tab-optimize");
await page.waitForTimeout(1500);
await page.screenshot({ path: "C:/Users/David/OneDrive/Documents/Claude/Projects/petrolprice/tests/v_fixed.png" });
console.log("screenshot saved");
await browser.close();
