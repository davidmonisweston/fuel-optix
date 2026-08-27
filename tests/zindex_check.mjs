import { webkit, devices } from "playwright";
const browser = await webkit.launch();
const ctx = await browser.newContext({ ...devices["iPhone 14"] });
const page = await ctx.newPage();
await page.goto("https://fuel.informededucation.com/", { waitUntil: "load" });
await page.waitForTimeout(1500);
await page.tap("#tab-optimize");
await page.waitForTimeout(400);

const z = await page.evaluate(() => {
  const out = {};
  document.querySelectorAll(".leaflet-pane, #sidebar, header, #map").forEach(el => {
    const cs = getComputedStyle(el);
    out[el.id || el.className.split(" ")[0]] = `z=${cs.zIndex} pos=${cs.position}`;
  });
  // What's at the centre of the screen? (where the sidebar should be visible)
  out.elementAtCenter = document.elementFromPoint(195, 300)?.outerHTML.slice(0, 120);
  return out;
});
console.log(JSON.stringify(z, null, 2));
await browser.close();
