import { webkit, devices } from "playwright";
const browser = await webkit.launch();
const ctx = await browser.newContext({ ...devices["iPhone 14"] });
const page = await ctx.newPage();

await page.goto("https://fuel.informededucation.com/", { waitUntil: "networkidle" });
await page.waitForTimeout(2000);
await page.screenshot({ path: "C:/Users/David/OneDrive/Documents/Claude/Projects/petrolprice/tests/v_before.png" });

await page.tap("#tab-optimize");
await page.waitForTimeout(2000);
await page.screenshot({ path: "C:/Users/David/OneDrive/Documents/Claude/Projects/petrolprice/tests/v_after.png" });

const probe = await page.evaluate(() => {
  const elAt = (x, y) => {
    const el = document.elementFromPoint(x, y);
    return el ? `${el.tagName}#${el.id || ""}.${(el.className || "").toString().slice(0, 40)}` : "(none)";
  };
  const sidebar = document.getElementById("sidebar");
  const sRect = sidebar.getBoundingClientRect();
  const sCS = getComputedStyle(sidebar);
  const allPanes = [...document.querySelectorAll(".leaflet-pane")].map(p => ({
    cls: p.className,
    z: getComputedStyle(p).zIndex,
    pos: getComputedStyle(p).position,
  }));
  return {
    sidebar: {
      rect: { x: sRect.x, y: sRect.y, w: sRect.width, h: sRect.height },
      bg: sCS.backgroundColor,
      display: sCS.display,
      z: sCS.zIndex,
    },
    panes: allPanes,
    centerEl: elAt(195, 200),
    centerEl2: elAt(195, 400),
    bottomBar: elAt(50, 700),
  };
});
console.log(JSON.stringify(probe, null, 2));
await browser.close();
