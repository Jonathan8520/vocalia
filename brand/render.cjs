// Rend des fichiers SVG en PNG avec Chromium (Playwright).
// Usage : node brand/render.cjs entree.svg sortie.png taille [fond]
const { chromium } = require('playwright');
const { readFileSync } = require('node:fs');
(async () => {
const [,, input, output, sizeArg, bg] = process.argv;
const size = parseInt(sizeArg || '512', 10);
const svg = readFileSync(input, 'utf8');
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: size, height: size }, deviceScaleFactor: 1 });
await page.setContent(`<html><body style="margin:0;background:${bg || 'transparent'}">
<img src="data:image/svg+xml;base64,${Buffer.from(svg).toString('base64')}" width="${size}" height="${size}" style="display:block"></body></html>`);
await page.waitForTimeout(50);
await page.screenshot({ path: output, omitBackground: !bg });
await browser.close();
})();
