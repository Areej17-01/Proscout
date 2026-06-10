const canvas = document.querySelector("#heroCanvas");
const context = canvas.getContext("2d");
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

let width = 0;
let height = 0;
let frame = 0;
let nodes = [];

function resize() {
  const ratio = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  width = rect.width;
  height = rect.height;
  canvas.width = width * ratio;
  canvas.height = height * ratio;
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  nodes = Array.from({ length: Math.max(52, Math.floor(width / 18)) }, () => ({
    x: Math.random() * width,
    y: Math.random() * height,
    vx: (Math.random() - 0.5) * 0.28,
    vy: (Math.random() - 0.5) * 0.28,
    r: 1 + Math.random() * 2.8,
  }));
}

function drawGrid() {
  context.lineWidth = 1;
  context.strokeStyle = "rgba(255, 255, 255, 0.045)";
  const spacing = 52;
  const offset = (frame * 0.22) % spacing;

  for (let x = -spacing + offset; x < width + spacing; x += spacing) {
    context.beginPath();
    context.moveTo(x, 0);
    context.lineTo(x + height * 0.24, height);
    context.stroke();
  }

  for (let y = -spacing + offset; y < height + spacing; y += spacing) {
    context.beginPath();
    context.moveTo(0, y);
    context.lineTo(width, y - width * 0.08);
    context.stroke();
  }
}

function drawNodes() {
  nodes.forEach((node, index) => {
    node.x += node.vx;
    node.y += node.vy;
    if (node.x < -20) node.x = width + 20;
    if (node.x > width + 20) node.x = -20;
    if (node.y < -20) node.y = height + 20;
    if (node.y > height + 20) node.y = -20;

    for (let j = index + 1; j < nodes.length; j += 1) {
      const other = nodes[j];
      const dx = node.x - other.x;
      const dy = node.y - other.y;
      const distance = Math.sqrt(dx * dx + dy * dy);
      if (distance < 148) {
        context.strokeStyle = `rgba(85, 224, 207, ${0.12 - distance / 1500})`;
        context.beginPath();
        context.moveTo(node.x, node.y);
        context.lineTo(other.x, other.y);
        context.stroke();
      }
    }

    context.beginPath();
    context.fillStyle = index % 7 === 0 ? "#f2c94c" : "#55e0cf";
    context.arc(node.x, node.y, node.r, 0, Math.PI * 2);
    context.fill();
  });
}

function draw() {
  context.clearRect(0, 0, width, height);
  context.fillStyle = "#070a0e";
  context.fillRect(0, 0, width, height);
  drawGrid();
  drawNodes();

  frame += 1;
  if (!reducedMotion) requestAnimationFrame(draw);
}

resize();
window.addEventListener("resize", resize);
draw();
