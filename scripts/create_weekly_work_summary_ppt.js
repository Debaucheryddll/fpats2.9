const pptxgen = require("pptxgenjs");
const fs = require("fs");
const path = require("path");

const pptx = new pptxgen();
pptx.layout = "LAYOUT_WIDE";
pptx.author = "Codex";
pptx.subject = "FPGA 幅值检测与软件链路联调工作总结";
pptx.title = "周一周二主要工作总结";
pptx.company = "FPATS";
pptx.lang = "zh-CN";
pptx.theme = {
  headFontFace: "Microsoft YaHei",
  bodyFontFace: "Microsoft YaHei",
  lang: "zh-CN",
};
pptx.defineSlideMaster({
  title: "MASTER",
  background: { color: "07111F" },
  objects: [
    {
      line: {
        x: 0.65,
        y: 7.12,
        w: 12.05,
        h: 0,
        line: { color: "203247", width: 1 },
      },
    },
    {
      text: {
        text: "FPATS · FPGA / Server / GUI 联调",
        options: {
          x: 0.7,
          y: 7.18,
          w: 4.5,
          h: 0.18,
          fontFace: "Microsoft YaHei",
          fontSize: 8.5,
          color: "64748B",
          margin: 0,
        },
      },
    },
    {
      text: {
        text: "2026.06.30",
        options: {
          x: 10.8,
          y: 7.18,
          w: 1.8,
          h: 0.18,
          align: "right",
          fontFace: "Microsoft YaHei",
          fontSize: 8.5,
          color: "64748B",
          margin: 0,
        },
      },
    },
  ],
  slideNumber: {
    x: 12.63,
    y: 7.16,
    w: 0.22,
    h: 0.18,
    color: "64748B",
    fontFace: "Aptos",
    fontSize: 8.5,
    align: "right",
  },
});

const C = {
  bg: "07111F",
  panel: "0D1B2A",
  panel2: "102236",
  line: "203247",
  white: "F8FAFC",
  muted: "94A3B8",
  dim: "64748B",
  cyan: "22D3EE",
  blue: "3B82F6",
  green: "34D399",
  amber: "FBBF24",
  rose: "FB7185",
};

const shape = pptx.ShapeType;

function addTitle(slide, eyebrow, title, subtitle, badge) {
  slide.addText(eyebrow, {
    x: 0.72,
    y: 0.38,
    w: 4.8,
    h: 0.24,
    fontFace: "Microsoft YaHei",
    fontSize: 10,
    bold: true,
    charSpacing: 1.5,
    color: C.cyan,
    margin: 0,
  });
  slide.addText(title, {
    x: 0.7,
    y: 0.68,
    w: 10.7,
    h: 0.55,
    fontFace: "Microsoft YaHei",
    fontSize: 27,
    bold: true,
    color: C.white,
    margin: 0,
    breakLine: false,
  });
  slide.addText(subtitle, {
    x: 0.72,
    y: 1.25,
    w: 10.8,
    h: 0.34,
    fontFace: "Microsoft YaHei",
    fontSize: 11.5,
    color: C.muted,
    margin: 0,
  });
  slide.addShape(shape.roundRect, {
    x: 11.72,
    y: 0.45,
    w: 0.88,
    h: 0.5,
    rectRadius: 0.08,
    fill: { color: C.panel2 },
    line: { color: C.line, width: 1 },
  });
  slide.addText(badge, {
    x: 11.72,
    y: 0.57,
    w: 0.88,
    h: 0.18,
    align: "center",
    fontFace: "Aptos",
    fontSize: 11,
    bold: true,
    color: C.white,
    margin: 0,
  });
}

function addCard(slide, x, y, w, h, options = {}) {
  slide.addShape(shape.roundRect, {
    x,
    y,
    w,
    h,
    rectRadius: options.radius || 0.08,
    fill: { color: options.fill || C.panel, transparency: options.transparency || 0 },
    line: { color: options.line || C.line, width: options.lineWidth || 1 },
    shadow: options.shadow
      ? { type: "outer", color: "000000", opacity: 0.22, blur: 2, angle: 45, distance: 1 }
      : undefined,
  });
}

function addSectionLabel(slide, text, x, y, w, accent = C.cyan) {
  slide.addShape(shape.rect, {
    x,
    y: y + 0.01,
    w: 0.05,
    h: 0.22,
    fill: { color: accent },
    line: { color: accent, transparency: 100 },
  });
  slide.addText(text, {
    x: x + 0.13,
    y,
    w: w - 0.13,
    h: 0.24,
    fontFace: "Microsoft YaHei",
    fontSize: 11.5,
    bold: true,
    color: C.white,
    margin: 0,
  });
}

function addBulletList(slide, items, x, y, w, h, color = C.white, fontSize = 12.5) {
  const runs = [];
  items.forEach((item, index) => {
    runs.push({
      text: item,
      options: {
        bullet: { indent: 12 },
        hanging: 3,
        breakLine: index < items.length - 1,
      },
    });
  });
  slide.addText(runs, {
    x,
    y,
    w,
    h,
    fontFace: "Microsoft YaHei",
    fontSize,
    color,
    breakLine: false,
    margin: 0.03,
    paraSpaceAfterPt: 8,
    valign: "mid",
  });
}

function addPipelineBlock(slide, x, y, w, h, title, caption, accent) {
  addCard(slide, x, y, w, h, { fill: C.panel2, line: accent });
  slide.addShape(shape.ellipse, {
    x: x + 0.16,
    y: y + 0.18,
    w: 0.34,
    h: 0.34,
    fill: { color: accent, transparency: 8 },
    line: { color: accent, transparency: 100 },
  });
  slide.addText(title, {
    x: x + 0.58,
    y: y + 0.16,
    w: w - 0.7,
    h: 0.3,
    fontFace: "Microsoft YaHei",
    fontSize: 13,
    bold: true,
    color: C.white,
    margin: 0,
  });
  slide.addText(caption, {
    x: x + 0.17,
    y: y + 0.6,
    w: w - 0.34,
    h: h - 0.72,
    fontFace: "Microsoft YaHei",
    fontSize: 9.5,
    color: C.muted,
    margin: 0,
    align: "center",
    valign: "mid",
  });
}

function addArrow(slide, x, y, w, color = C.dim) {
  slide.addShape(shape.chevron, {
    x,
    y,
    w,
    h: 0.34,
    fill: { color, transparency: 10 },
    line: { color, transparency: 100 },
  });
}

function addMetric(slide, x, y, number, label, accent) {
  slide.addText(number, {
    x,
    y,
    w: 1.2,
    h: 0.48,
    fontFace: "Aptos Display",
    fontSize: 25,
    bold: true,
    color: accent,
    align: "center",
    margin: 0,
  });
  slide.addText(label, {
    x: x - 0.15,
    y: y + 0.52,
    w: 1.5,
    h: 0.28,
    fontFace: "Microsoft YaHei",
    fontSize: 9,
    color: C.muted,
    align: "center",
    margin: 0,
  });
}

function addLineBetween(slide, x1, y1, x2, y2, lineOptions) {
  const left = Math.min(x1, x2);
  const top = Math.min(y1, y2);
  const width = Math.abs(x2 - x1);
  const height = Math.abs(y2 - y1);
  slide.addShape(shape.line, {
    x: left,
    y: top,
    w: width,
    h: height,
    flipH: x2 < x1,
    flipV: (x2 >= x1 && y2 < y1) || (x2 < x1 && y2 >= y1),
    line: lineOptions,
  });
}

function addMiniWave(slide, x, y, w, h, color, phase = 0, baseline = 0.5, amp = 0.35) {
  const points = 42;
  let prev = null;
  for (let i = 0; i < points; i += 1) {
    const px = x + (i / (points - 1)) * w;
    const value = baseline + amp * Math.sin((i / (points - 1)) * Math.PI * 3.2 + phase);
    const py = y + h * (1 - value);
    if (prev) {
      addLineBetween(slide, prev.x, prev.y, px, py, {
        color,
        width: 2,
        beginArrowType: "none",
        endArrowType: "none",
      });
    }
    prev = { x: px, y: py };
  }
}

function includeSlide(number) {
  if (!process.env.PPT_ONLY) return true;
  return process.env.PPT_ONLY.split(",").map(Number).includes(number);
}

// Slide 1: Monday
if (includeSlide(1)) {
  const slide = pptx.addSlide("MASTER");
  addTitle(
    slide,
    "MONDAY · GATEWARE",
    "周一｜从功率语义迁移到 CORDIC 幅值链路",
    "目标：用真实幅值参与归一化误差计算，解决两路 BPD 天生存在约 10 dB 幅度差的问题。",
    "6/29"
  );

  const y = 1.92;
  const blockW = 2.05;
  const gap = 0.38;
  const xs = [0.72, 0.72 + blockW + gap, 0.72 + 2 * (blockW + gap), 0.72 + 3 * (blockW + gap), 0.72 + 4 * (blockW + gap)];
  addPipelineBlock(slide, xs[0], y, blockW, 1.22, "BPD A / B", "两路探测信号\n幅度不一致", C.rose);
  addPipelineBlock(slide, xs[1], y, blockW, 1.22, "I / Q 解调", "低通后的\n正交分量", C.blue);
  addPipelineBlock(slide, xs[2], y, blockW, 1.22, "CORDIC 幅值", "A = √(I² + Q²)\n双通道并行", C.cyan);
  addPipelineBlock(slide, xs[3], y, blockW, 1.22, "相对增益", "Gain A / Gain B\nQ4.12，默认 1.0", C.amber);
  addPipelineBlock(slide, xs[4], y, blockW, 1.22, "归一化误差", "E = (A − B)\n÷ (A + B)", C.green);
  for (let i = 0; i < 4; i += 1) {
    addArrow(slide, xs[i] + blockW + 0.07, y + 0.45, 0.24);
  }

  addCard(slide, 0.72, 3.52, 4.08, 2.95, { shadow: true });
  addSectionLabel(slide, "核心算法", 0.98, 3.8, 3.4, C.cyan);
  slide.addText("幅值恢复", {
    x: 1.0,
    y: 4.25,
    w: 1.05,
    h: 0.26,
    fontSize: 10,
    color: C.muted,
    margin: 0,
  });
  slide.addText("A ≈ CORDIC_raw × 4 / 1.64676", {
    x: 1.0,
    y: 4.55,
    w: 3.45,
    h: 0.38,
    fontFace: "Cambria Math",
    fontSize: 17,
    bold: true,
    color: C.white,
    margin: 0,
  });
  slide.addText("误差计算", {
    x: 1.0,
    y: 5.12,
    w: 1.05,
    h: 0.26,
    fontSize: 10,
    color: C.muted,
    margin: 0,
  });
  slide.addText("E = (GainA·A − GainB·B) / (GainA·A + GainB·B)", {
    x: 1.0,
    y: 5.42,
    w: 3.55,
    h: 0.58,
    fontFace: "Cambria Math",
    fontSize: 15,
    bold: true,
    color: C.green,
    margin: 0,
    fit: "shrink",
  });
  slide.addText("Q4.12 乘法后右移 12 位，恢复正确的幅值量纲。", {
    x: 1.0,
    y: 6.08,
    w: 3.5,
    h: 0.24,
    fontSize: 9.5,
    color: C.muted,
    margin: 0,
  });

  addCard(slide, 5.05, 3.52, 3.35, 2.95, { shadow: true });
  addSectionLabel(slide, "完成的工程改动", 5.32, 3.8, 2.7, C.amber);
  addBulletList(
    slide,
    [
      "A、B 两路新增并行 CORDIC 幅值输出",
      "两路独立相对增益参数，GUI 可调",
      "CSR 与 server 统一为 amplitude 语义",
      "加入低幅值门限与启动阶段保护",
    ],
    5.3,
    4.2,
    2.85,
    1.85,
    C.white,
    11
  );

  addCard(slide, 8.65, 3.52, 3.95, 2.95, { shadow: true });
  addSectionLabel(slide, "验证重点", 8.92, 3.8, 3.2, C.green);
  addBulletList(
    slide,
    [
      "相等幅值时误差接近 0",
      "正、负不平衡方向正确",
      "约 10 dB 差异按幅值域计算",
      "最大 I/Q 输入不溢出",
      "流水线未就绪时输出受控",
    ],
    8.9,
    4.17,
    3.38,
    2.05,
    C.white,
    11
  );
  slide.addText("结果", {
    x: 11.18,
    y: 5.95,
    w: 0.42,
    h: 0.2,
    fontSize: 9,
    color: C.dim,
    margin: 0,
  });
  slide.addShape(shape.roundRect, {
    x: 11.63,
    y: 5.89,
    w: 0.46,
    h: 0.28,
    fill: { color: C.green, transparency: 5 },
    line: { color: C.green, transparency: 100 },
  });
  slide.addText("通过", {
    x: 11.63,
    y: 5.96,
    w: 0.46,
    h: 0.12,
    align: "center",
    fontSize: 8.5,
    bold: true,
    color: C.bg,
    margin: 0,
  });
}

// Slide 2: Tuesday
if (includeSlide(2)) {
  const slide = pptx.addSlide("MASTER");
  addTitle(
    slide,
    "TUESDAY · INTEGRATION",
    "周二｜Vivado、CSR、Server 与 GUI 全链路联调",
    "从“能综合”推进到“能读取、能标定、能显示、能记录”，并关闭无效的后台统计开销。",
    "6/30"
  );

  addCard(slide, 0.72, 1.78, 11.88, 1.12, { fill: "0B1D2E", line: "24445D" });
  addSectionLabel(slide, "时序约束问题定位与修复", 0.98, 2.0, 2.7, C.blue);
  slide.addText("原顺序", {
    x: 3.38,
    y: 1.96,
    w: 0.7,
    h: 0.2,
    fontSize: 9,
    color: C.rose,
    bold: true,
    align: "center",
    margin: 0,
  });
  slide.addShape(shape.roundRect, {
    x: 4.08,
    y: 1.9,
    w: 1.45,
    h: 0.34,
    fill: { color: "3A1D2A" },
    line: { color: C.rose, width: 1 },
  });
  slide.addText("set_clock_groups", {
    x: 4.13,
    y: 1.99,
    w: 1.35,
    h: 0.12,
    fontFace: "Consolas",
    fontSize: 8.5,
    color: C.rose,
    align: "center",
    margin: 0,
  });
  addArrow(slide, 5.63, 1.9, 0.28, C.rose);
  slide.addText("clock 尚未创建 → 空对象", {
    x: 5.98,
    y: 1.97,
    w: 1.85,
    h: 0.2,
    fontSize: 9,
    color: C.muted,
    margin: 0,
  });

  slide.addText("修复后", {
    x: 3.38,
    y: 2.45,
    w: 0.7,
    h: 0.2,
    fontSize: 9,
    color: C.green,
    bold: true,
    align: "center",
    margin: 0,
  });
  const orderX = [4.08, 5.85, 7.65, 9.42];
  const orderT = ["read top.xdc", "read PS7 XDC", "read clock XDC", "set_clock_groups"];
  orderX.forEach((x, idx) => {
    slide.addShape(shape.roundRect, {
      x,
      y: 2.39,
      w: 1.42,
      h: 0.34,
      fill: { color: idx === 3 ? "12372E" : C.panel2 },
      line: { color: idx === 3 ? C.green : C.blue, width: 1 },
    });
    slide.addText(orderT[idx], {
      x: x + 0.04,
      y: 2.48,
      w: 1.34,
      h: 0.12,
      fontFace: "Consolas",
      fontSize: 7.7,
      color: idx === 3 ? C.green : C.white,
      align: "center",
      margin: 0,
    });
    if (idx < orderX.length - 1) addArrow(slide, x + 1.49, 2.39, 0.2, C.dim);
  });
  slide.addText("6.30 报告中跨域违例已从 Inter Clock Table 消失", {
    x: 10.98,
    y: 2.42,
    w: 1.35,
    h: 0.3,
    fontSize: 8.2,
    color: C.green,
    align: "center",
    margin: 0,
  });

  // Calibration chart
  addCard(slide, 0.72, 3.18, 5.72, 3.48, { shadow: true });
  addSectionLabel(slide, "Vpp 标定：GUI 设定值 → 示波器实测值", 0.98, 3.45, 4.85, C.cyan);
  const cx = 1.28;
  const cy = 4.16;
  const cw = 4.55;
  const ch = 1.75;
  slide.addShape(shape.line, {
    x: cx,
    y: cy + ch,
    w: cw,
    h: 0,
    line: { color: C.dim, width: 1.2 },
  });
  slide.addShape(shape.line, {
    x: cx,
    y: cy,
    w: 0,
    h: ch,
    line: { color: C.dim, width: 1.2 },
  });
  for (let i = 0; i <= 4; i += 1) {
    const yy = cy + ch - (i / 4) * ch;
    slide.addShape(shape.line, {
      x: cx,
      y: yy,
      w: cw,
      h: 0,
      line: { color: C.line, width: 0.6, transparency: 25 },
    });
    slide.addText((i * 0.55).toFixed(i === 0 ? 0 : 2), {
      x: cx - 0.38,
      y: yy - 0.08,
      w: 0.3,
      h: 0.14,
      fontFace: "Aptos",
      fontSize: 7.5,
      color: C.dim,
      align: "right",
      margin: 0,
    });
  }
  for (let i = 0; i <= 4; i += 1) {
    const xx = cx + (i / 4) * cw;
    slide.addText((i * 0.4).toFixed(1), {
      x: xx - 0.15,
      y: cy + ch + 0.08,
      w: 0.3,
      h: 0.14,
      fontFace: "Aptos",
      fontSize: 7.5,
      color: C.dim,
      align: "center",
      margin: 0,
    });
  }
  const fitGain = 1.3161235955;
  const maxX = 1.65;
  const maxY = 2.2;
  addLineBetween(
    slide,
    cx,
    cy + ch,
    cx + (maxX / 1.65) * cw,
    cy + ch - (fitGain * maxX / maxY) * ch,
    { color: C.cyan, width: 2.2 }
  );
  const calibrationPoints = [
    [0.6, 0.769],
    [0.8, 1.08],
    [1.6, 2.1],
  ];
  calibrationPoints.forEach(([vx, vy]) => {
    const px = cx + (vx / 1.65) * cw;
    const py = cy + ch - (vy / maxY) * ch;
    slide.addShape(shape.ellipse, {
      x: px - 0.065,
      y: py - 0.065,
      w: 0.13,
      h: 0.13,
      fill: { color: C.amber },
      line: { color: "FFF7D6", width: 0.8 },
    });
    slide.addText(`${vx.toFixed(1)} → ${vy.toFixed(vy < 1 ? 3 : 2)} V`, {
      x: px - 0.45,
      y: py - 0.28,
      w: 0.9,
      h: 0.14,
      fontFace: "Aptos",
      fontSize: 7.5,
      color: C.white,
      align: "center",
      margin: 0,
    });
  });
  slide.addText("拟合：Vout ≈ 1.316 × Vset", {
    x: 3.62,
    y: 4.18,
    w: 1.75,
    h: 0.22,
    fontFace: "Aptos",
    fontSize: 10,
    bold: true,
    color: C.cyan,
    align: "right",
    margin: 0,
  });
  slide.addText("GUI 设定 / V", {
    x: 3.0,
    y: 6.17,
    w: 1.2,
    h: 0.18,
    fontSize: 8,
    color: C.dim,
    align: "center",
    margin: 0,
  });
  slide.addText("示波器 / Vpp", {
    x: 0.76,
    y: 4.85,
    w: 0.35,
    h: 0.7,
    fontSize: 8,
    color: C.dim,
    vert: "vert270",
    align: "center",
    margin: 0,
  });

  // GUI card
  addCard(slide, 6.72, 3.18, 5.88, 3.48, { shadow: true });
  addSectionLabel(slide, "GUI 与采集链路", 6.98, 3.45, 4.9, C.green);
  slide.addShape(shape.roundRect, {
    x: 7.03,
    y: 3.92,
    w: 2.55,
    h: 1.48,
    fill: { color: "071723" },
    line: { color: "1E3A4E", width: 1 },
  });
  for (let i = 0; i <= 4; i += 1) {
    const yy = 4.08 + i * 0.27;
    slide.addShape(shape.line, {
      x: 7.17,
      y: yy,
      w: 2.2,
      h: 0,
      line: { color: C.line, transparency: 20, width: 0.5 },
    });
  }
  addMiniWave(slide, 7.17, 4.08, 2.2, 1.08, C.cyan, 0.25, 0.43, 0.22);
  addMiniWave(slide, 7.17, 4.08, 2.2, 1.08, C.amber, 1.15, 0.62, 0.16);
  slide.addText("0", {
    x: 6.98,
    y: 5.06,
    w: 0.14,
    h: 0.12,
    fontSize: 7,
    color: C.dim,
    margin: 0,
  });
  slide.addText("2 Vpp", {
    x: 6.92,
    y: 3.98,
    w: 0.35,
    h: 0.12,
    fontSize: 7,
    color: C.dim,
    margin: 0,
  });
  slide.addText("Amplitude A", {
    x: 7.13,
    y: 5.48,
    w: 0.92,
    h: 0.16,
    fontSize: 8,
    color: C.cyan,
    margin: 0,
  });
  slide.addText("Amplitude B", {
    x: 8.35,
    y: 5.48,
    w: 0.92,
    h: 0.16,
    fontSize: 8,
    color: C.amber,
    margin: 0,
  });
  addBulletList(
    slide,
    [
      "Power A/B 曲线改为幅值 A/B，右轴固定 0–2 Vpp",
      "状态栏显示实际 Vpp；门限统一为 0.001 V",
      "20 Hz CSV 改为记录两路幅值",
      "关闭 signal_stats、性能 CSV 与 InfluxDB",
    ],
    9.83,
    3.91,
    2.46,
    1.95,
    C.white,
    10.2
  );
  slide.addShape(shape.roundRect, {
    x: 7.04,
    y: 5.93,
    w: 5.25,
    h: 0.42,
    fill: { color: "10312E" },
    line: { color: C.green, transparency: 25, width: 1 },
  });
  slide.addText("CSR → Server → GUI 数据语义已经统一为 amplitude", {
    x: 7.23,
    y: 6.05,
    w: 4.87,
    h: 0.15,
    fontSize: 9.5,
    bold: true,
    color: C.green,
    align: "center",
    margin: 0,
  });
}

// Slide 3: Results and next steps
if (includeSlide(3)) {
  const slide = pptx.addSlide("MASTER");
  addTitle(
    slide,
    "RESULT · CURRENT STATE",
    "当前结果｜幅值数据已经贯通，下一步进入板上验证",
    "主链路保持精简：只保留实时误差与幅值显示，独立 20 Hz 记录用于实验数据留存。",
    "NOW"
  );

  addCard(slide, 0.72, 1.82, 8.28, 1.62, { fill: "0B1D2E", line: "24445D" });
  addSectionLabel(slide, "当前有效数据流", 0.98, 2.03, 2.4, C.cyan);
  const fx = [1.02, 3.04, 5.1, 7.16];
  const fw = 1.55;
  const ft = [
    ["FPGA CSR", "约 300 Hz\n误差 + 幅值 A/B"],
    ["Server", "CORDIC 比例恢复\n发布最新状态"],
    ["GUI", "约 143 Hz\n0–2 Vpp 曲线"],
    ["CSV", "20 Hz\n幅值 A/B"],
  ];
  const fc = [C.blue, C.cyan, C.green, C.amber];
  ft.forEach((entry, idx) => {
    slide.addShape(shape.roundRect, {
      x: fx[idx],
      y: 2.43,
      w: fw,
      h: 0.69,
      fill: { color: C.panel2 },
      line: { color: fc[idx], width: 1.1 },
    });
    slide.addText(entry[0], {
      x: fx[idx] + 0.08,
      y: 2.51,
      w: fw - 0.16,
      h: 0.2,
      fontSize: 11,
      bold: true,
      color: C.white,
      align: "center",
      margin: 0,
    });
    slide.addText(entry[1], {
      x: fx[idx] + 0.08,
      y: 2.75,
      w: fw - 0.16,
      h: 0.28,
      fontSize: 8,
      color: C.muted,
      align: "center",
      margin: 0,
      breakLine: false,
    });
    if (idx < ft.length - 1) addArrow(slide, fx[idx] + fw + 0.12, 2.61, 0.23, C.dim);
  });

  addCard(slide, 9.28, 1.82, 3.32, 1.62, { shadow: true });
  addSectionLabel(slide, "6.30 最新实现结果", 9.54, 2.03, 2.5, C.green);
  addMetric(slide, 9.48, 2.38, "74.0%", "LUT", C.blue);
  addMetric(slide, 10.47, 2.38, "92.5%", "DSP", C.amber);
  addMetric(slide, 11.46, 2.38, "0", "布线错误", C.green);

  addCard(slide, 0.72, 3.72, 7.62, 2.82, { shadow: true });
  addSectionLabel(slide, "实现结果对比｜6.29 build → 6.30 build", 0.98, 3.99, 4.8, C.green);
  const statusRows = [
    ["Slice LUT", "13,044 → 13,029", "−15"],
    ["寄存器", "14,213 → 14,143", "−70"],
    ["DSP / BRAM", "74 / 32 → 74 / 32", "持平"],
    ["跨时钟违例", "clk_fpga_0 ↔ clk_2：98 → 0", "已清除"],
    ["WNS / TNS", "−5.165 / −24,298.6 → −5.538 / −34,498.2 ns", "待优化"],
  ];
  const sy = 4.42;
  statusRows.forEach((row, idx) => {
    const ry = sy + idx * 0.39;
    if (idx > 0) {
      slide.addShape(shape.line, {
        x: 1.0,
        y: ry - 0.08,
        w: 7.05,
        h: 0,
        line: { color: C.line, width: 0.6 },
      });
    }
    slide.addText(row[0], {
      x: 1.0,
      y: ry,
      w: 1.25,
      h: 0.22,
      fontFace: "Aptos",
      fontSize: 9.5,
      bold: true,
      color: C.cyan,
      margin: 0,
    });
    slide.addText(row[1], {
      x: 2.28,
      y: ry,
      w: 4.65,
      h: 0.22,
      fontSize: 9.3,
      color: C.white,
      margin: 0,
      fit: "shrink",
    });
    slide.addShape(shape.roundRect, {
      x: 7.15,
      y: ry - 0.02,
      w: 0.7,
      h: 0.27,
      fill: { color: idx === 4 ? "3A2E12" : "12372E" },
      line: { color: idx === 4 ? C.amber : C.green, transparency: 100 },
    });
    slide.addText(row[2], {
      x: 7.15,
      y: ry + 0.05,
      w: 0.7,
      h: 0.12,
      fontSize: 8,
      bold: true,
      color: idx === 4 ? C.amber : C.green,
      align: "center",
      margin: 0,
    });
  });
  slide.addText("实现状态：25,586 条可布线网络全部完成；总功耗 2.473 W；当前主要风险仍是 clk_2 域内部时序。", {
    x: 1.0,
    y: 6.37,
    w: 7.0,
    h: 0.18,
    fontSize: 8.5,
    color: C.muted,
    margin: 0,
    fit: "shrink",
  });

  addCard(slide, 8.62, 3.72, 3.98, 2.82, { shadow: true });
  addSectionLabel(slide, "建议的下一步", 8.88, 3.99, 3.15, C.amber);
  const nextSteps = [
    ["01", "优先定位 clk_2 域 −5.538 ns 的内部关键路径"],
    ["02", "部署最新 server / GUI，板上复测幅值与误差方向"],
    ["03", "用多组示波器数据复核 A、B 两路独立标定"],
    ["04", "决定 20 Hz CSV 是否直接保存 Vpp"],
  ];
  nextSteps.forEach((item, idx) => {
    const ny = 4.39 + idx * 0.49;
    slide.addShape(shape.ellipse, {
      x: 8.93,
      y: ny,
      w: 0.32,
      h: 0.32,
      fill: { color: idx === 0 ? C.amber : C.panel2 },
      line: { color: C.amber, width: 1 },
    });
    slide.addText(item[0], {
      x: 8.93,
      y: ny + 0.09,
      w: 0.32,
      h: 0.1,
      fontFace: "Aptos",
      fontSize: 7.5,
      bold: true,
      color: idx === 0 ? C.bg : C.amber,
      align: "center",
      margin: 0,
    });
    slide.addText(item[1], {
      x: 9.38,
      y: ny + 0.01,
      w: 2.9,
      h: 0.31,
      fontSize: 9.2,
      color: C.white,
      margin: 0,
      valign: "mid",
      fit: "shrink",
    });
  });

  slide.addShape(shape.roundRect, {
    x: 0.72,
    y: 6.72,
    w: 11.88,
    h: 0.28,
    fill: { color: "0E2B32" },
    line: { color: C.cyan, transparency: 70, width: 1 },
  });
  slide.addText("结论：A/B 幅值链路已经贯通；跨时钟约束生效，但 clk_2 域仍需继续做时序收敛。回归：Gateware 17 / GUI 10 / Server 32。", {
    x: 1.0,
    y: 6.79,
    w: 11.3,
    h: 0.12,
    fontSize: 9.5,
    bold: true,
    color: C.cyan,
    align: "center",
    margin: 0,
  });
}

const outputPath = path.resolve(
  process.cwd(),
  "reports",
  process.env.PPT_OUTPUT_NAME || "周一周二_FPGA开发工作总结_2026-06-30.pptx"
);

fs.mkdirSync(path.dirname(outputPath), { recursive: true });

async function main() {
  await pptx.writeFile({ fileName: outputPath });
  console.log(`Wrote ${outputPath}`);
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
