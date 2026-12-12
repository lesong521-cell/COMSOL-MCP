// Rebuild the README figure from example 08. No Python or npm packages required.
// node examples/joule-report.mjs outputs/joule-live outputs/joule-live/report.svg
import {readFileSync, writeFileSync} from "node:fs";
import {join} from "node:path";

const [, , folder, output] = process.argv;
if (!folder || !output || !output.endsWith(".svg")) {
  throw new Error("Usage: node examples/joule-report.mjs <live-folder> <new-file.svg>");
}
const read = name => readFileSync(join(folder, name), "utf8").trim().split(/\r?\n/);
const [, ...cases] = read("summary.csv");
if (cases.length !== 3 || !cases.every(row => row.startsWith("live,") && row.includes(",PASS,"))) {
  throw new Error("Expected all three passing live cases. Mock runs have no numerical evidence.");
}

const volts = [0, 1, 2];
const samples = volts.map(v => {
  const [header, ...rows] = read("joule_" + v + "V_T.csv");
  if (header !== "x,y,z,T" || rows.length < 100) throw new Error("Missing temperature data");
  const data = rows.map(row => {
    const [x, , , T] = row.split(",").map(Number);
    const s = x / 0.1;
    if (!(s >= 0 && s <= 1 && Math.abs(T - (300 + 50 * v * v * s * (1 - s))) <= 0.05)) {
      throw new Error("Invalid bar coordinates or temperature outside example 08 tolerance");
    }
    return {s, T};
  });
  // Sample nearest nodes at 5 mm intervals. Omit the coincident end markers.
  return Array.from({length: 21}, (_, i) => {
    const dist = p => Math.abs(p.s - i / 20);
    const nearest = data.reduce((a, b) => dist(a) < dist(b) ? a : b);
    if (dist(nearest) > 0.01) throw new Error("Insufficient axial sampling");
    return nearest;
  });
});
const f = n => n.toFixed(2);
const colors = ["#8aa8d5", "#43d6cc", "#ffb259"];
const svg = [];
function label(x, y, text, size, color = "#eff7ff", weight = 400, anchor = "start") {
  svg.push('<text x="'+x+'" y="'+y+'" text-anchor="'+anchor+'" fill="'+color+
    '" font-size="'+size+'" font-weight="'+weight+'">'+text+'</text>');
}
function line(x1, y1, x2, y2, color, w = 1) {
  svg.push('<path d="M'+x1+' '+y1+' L'+x2+' '+y2+'" stroke="'+color+'" stroke-width="'+w+'"/>');
}
svg.push('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1360 520" role="img" aria-labelledby="title desc">',
  '<title id="title">Joule heating in a solid conductor</title>',
  '<desc id="desc">The 2 V temperature peaks at 350 kelvin halfway along the bar. The measured temperature rise at 1 V is one quarter as large.</desc>',
  '<defs><linearGradient id="bg" x2="1" y2="1"><stop stop-color="#112742"/><stop offset="1" stop-color="#081423"/></linearGradient>',
  '<linearGradient id="heat">');
// Interpolate the 2 V axial samples across the schematic. The wireframe is illustrative.
const palette = [[43,111,234],[24,184,218],[51,211,192],[247,211,106],[252,129,65]];
for (const {s, T} of samples[2]) {
  const u = Math.min(4, Math.max(0, (T - 300) / 12.5));
  const a = Math.min(3, Math.floor(u));
  const rgb = palette[a].map((n, j) => Math.round(n + (u-a)*(palette[a+1][j]-n)));
  svg.push('<stop offset="'+s+'" stop-color="rgb('+rgb.join(",")+')"/>');
}
svg.push('</linearGradient><pattern id="grid" width="44" height="36" patternUnits="userSpaceOnUse">',
  '<path d="M0 0H44M0 36L22 0L44 36" fill="none" stroke="#10203d" stroke-opacity=".32" stroke-width="1.1"/>',
  '</pattern></defs><rect width="1360" height="520" rx="18" fill="url(#bg)"/>',
  '<g font-family="Inter,Segoe UI,Arial,sans-serif">');
const dim = "#a9c1db", teal = "#61ddd3";
label(54, 59, "COMSOL  /  LIVE BENCHMARK", 18, teal, 650);
label(50, 129, "Joule heating", 62, "#f5faff", 700);
label(53, 173, "Electric currents  →  Heat transfer in solids", 25, dim);
line(645, 49, 645, 469, "#30455f");
svg.push('<g transform="translate(70 304) skewY(-5)">',
  '<g transform="translate(66.68 -54) skewX(-51)">',
  '<rect width="462" height="54" fill="url(#heat)"/>',
  '<rect width="462" height="54" fill="url(#grid)"/>',
  '<rect width="462" height="54" fill="white" opacity=".12"/></g>',
  '<rect width="462" height="88" fill="url(#heat)"/>',
  '<rect width="462" height="88" fill="url(#grid)"/>',
  '<path d="M462 0l66.68 -54v88L462 88Z" fill="#244c9a" stroke="#477acc"/>',
  '<path d="M0 0H462l66.68 -54" fill="none" stroke="#e1fcff" stroke-width="1.7" opacity=".65"/></g>');
label(69, 423, "0 V", 20, dim, 600);
label(535, 387, "2 V", 20, dim, 600, "end");
label(53, 470, "100 × 20 × 20 mm   /   Both ends at 300 K", 23, "#cddcee", 500);

const X = s => 744 + 530 * s, Y = T => 390 - (T - 300) * 5.22;
label(699, 60, "Temperature (K)", 25, "#f5faff", 650);
line(958, 52, 999, 52, dim, 3);
label(1011, 59, "Analytical", 19, dim);
svg.push('<circle cx="1154" cy="52" r="6" fill="#0c1b30" stroke="#eff7ff" stroke-width="2.5"/>');
label(1170, 59, "COMSOL", 19, dim);
for (let T = 300; T <= 350; T += 10) {
  line(X(0), Y(T), X(1), Y(T), "#2e435e");
  label(X(0) - 17, Y(T) + 7, T, 20, dim, 400, "end");
}
for (const x of [0, 25, 50, 75, 100]) {
  line(X(x/100), Y(300), X(x/100), Y(350), "#263c53");
  label(X(x/100), 427, x, 20, dim, 400, "middle");
}
label(X(.5), 472, "Position along bar (mm)", 22, "#cddcee", 500, "middle");
for (const v of volts) {
  const color = colors[v];
  svg.push('<path d="M744 390 Q1009 '+Y(300 + 25*v*v)+' 1274 390" stroke="'+color+'" stroke-width="3.2" fill="none"/>');
  for (const {s, T} of samples[v].slice(1,-1)) {
    svg.push('<circle cx="'+f(X(s))+'" cy="'+f(Y(T))+'" r="4.8" stroke="'+color+'" fill="#0c1b30" stroke-width="2.6"/>');
  }
  const x = v ? .5 : .68;
  label(X(x), Y(300 + 12.5*v*v) - 15, v+" V", 22, color, 700, "middle");
}
svg.push("</g></svg>");
writeFileSync(output, svg.join("\n")+"\n", {flag: "wx"});
