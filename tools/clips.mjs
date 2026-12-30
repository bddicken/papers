// Clips for tools/record.mjs: one short recording per thing worth showing.
// Paper positions are world coordinates on the computing map (from /api/search).
const ADAM = [0.5559852472389806, 0.7004011483314478];
const RESNET = [0.638355896516688, 0.7244798783220225];
const BERT = [0.4141871399950588, 0.7898308364693836];
const IMAGENET = [0.6612640884219347, 0.655495889017874];

export default [
  {
    name: "1-select-paper",
    async run(page, h) {
      await h.caption("Click a paper: its links draw out along their length");
      await h.click(...(await h.spot(...ADAM)), 900);
      await h.wait(5200);
      await h.caption("Nothing is drawn above the paper any more");
      await h.wait(2200);
      await h.click(...(await h.spot(...RESNET)), 900);
      await h.wait(5200);
      await h.press(".detail .icon-btn.close", 700);
      await h.wait(900);
    },
  },
  {
    name: "2-hover-links",
    async run(page, h) {
      await h.caption("Hover: links start under the dot and draw at one speed");
      for (const p of [ADAM, IMAGENET, BERT, RESNET]) {
        await h.move(...(await h.spot(...p)), 800);
        await h.wait(3600);
      }
      await h.caption("Every line ends at a dot");
      await h.wait(1800);
    },
  },
  {
    name: "3-arrangements",
    crf: 27, // every dot moves at once, which is costly to encode
    async run(page, h) {
      const names = { cites: "By citations", life: "By lifespan", now: "By recent citations", field: "By field" };
      for (const to of ["cites", "life", "now", "field"]) {
        await h.caption(`Arrange: ${names[to]}`);
        await h.press(`.lens button[data-lens=${to}]`, 700);
        await h.wait(2600);
      }
      await h.caption("Flip time");
      await h.press(".tools .tool[aria-label='Flip time']", 800);
      await h.wait(2000);
      await h.press(".tools .tool[aria-label='Flip time']", 200);
      await h.wait(2000);
    },
  },
  {
    name: "4-tabs",
    async run(page, h) {
      await h.caption("Switch an area off: the others spread into its space");
      for (const i of [5, 6, 2]) {
        await h.press(`.groups .group:nth-child(${i + 1})`, 700);
        await h.wait(1900);
      }
      await h.caption("Show every area again");
      await h.press(".group.reset", 700);
      await h.wait(2200);
    },
  },
  {
    name: "5-time-range",
    async run(page, h) {
      for (const [label, text] of [["The last 5 years", "Last 5 years: dots rescale and the view fills in"], ["The last 10 years", "Last 10 years"], ["The last 20 years", "Last 20 years"], ["All years", "All years"]]) {
        await h.caption(text);
        await h.press(`.range button[aria-label='${label}']`, 700);
        await h.wait(3000);
      }
    },
  },
  {
    name: "6-switch-map",
    async run(page, h) {
      await h.caption("Change map: the top row stays put");
      for (const name of ["Electrical", "Structural", "Computing"]) {
        await h.press(".brand .select-btn", 700);
        await h.wait(700);
        await h.press(`.select-menu [role=option]:has-text("${name}")`, 500);
        await h.wait(3200);
      }
    },
  },
  {
    name: "7-floating-panel",
    async run(page, h) {
      await h.caption("A paper opens in a panel over the map: the map does not move");
      await h.click(...(await h.spot(...ADAM)), 900);
      await h.wait(4200);
      await h.press(".detail .icon-btn.close", 700);
      await h.wait(900);
      await h.caption("A paper the panel would cover is slid clear of it");
      await h.click(1362, 408, 900);
      await h.wait(4200);
      await h.caption("Closing the panel lets the map glide back");
      await h.press(".detail .icon-btn.close", 700);
      await h.wait(1600);
      await h.caption("From the search, the paper lands in the part left free");
      await h.press(".search input", 700);
      await page.keyboard.type("Toy Models of Superposition", { delay: 38 });
      await page.waitForSelector(".result", { timeout: 5000 });
      await h.wait(800);
      await page.keyboard.press("Enter");
      await h.move(775, 24, 500);
      await h.wait(5000);
    },
  },
  {
    name: "8-map-menu",
    async run(page, h) {
      await h.caption("The map menu, and one typeface throughout");
      await h.press(".brand .select-btn", 800);
      await h.wait(900);
      for (const name of ["Aerospace", "Biomedical", "Structural", "Electrical"]) {
        const b = await page.locator(`.select-menu [role=option]:has-text("${name}")`).boundingBox();
        await h.move(b.x + 40, b.y + b.height / 2, 350);
        await h.wait(350);
      }
      await h.wait(600);
      await page.keyboard.press("Escape");
      await h.wait(600);
      await h.press(".pill", 800);
      await h.wait(3200);
      await h.press(".pill", 300);
      await h.wait(800);
    },
  },
  {
    name: "9-field-names",
    async run(page, h) {
      await h.caption("A third switch: the names of the fields on the map");
      for (let i = 0; i < 4; i++) {
        await h.press(".flags .flag[aria-label='Field names']", i ? 100 : 800);
        await h.wait(1700);
      }
    },
  },
  {
    name: "10-hover-pulse",
    async run(page, h) {
      await h.caption("Hover: the paper pulses and its links are drawn bold");
      for (const p of [ADAM, IMAGENET, BERT, RESNET]) {
        await h.move(...(await h.spot(...p)), 800);
        await h.wait(3400);
      }
    },
  },
];
