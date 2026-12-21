// Client-side compatibility, physics/clearance, 10-game FPS, bottleneck & LLM VRAM analyzer

const GAMES_BENCH = [
  ["Cyberpunk 2077 (Ultra + RT)", 0.88, 0.12, 74, true, "RT Ultra"],
  ["Black Myth: Wukong", 0.86, 0.14, 72, true, "Cinematic"],
  ["Valorant (Comp)", 0.35, 0.65, 420, false, "High FPS"],
  ["Counter-Strike 2", 0.48, 0.52, 265, false, "Medium-High"],
  ["Fortnite (DX12)", 0.60, 0.40, 175, false, "Comp DX12"],
  ["Red Dead Redemption 2", 0.82, 0.18, 104, false, "Ultra"],
  ["Baldur's Gate 3", 0.56, 0.44, 118, false, "Ultra (Act 3)"],
  ["Forza Horizon 5", 0.80, 0.20, 148, false, "Extreme"],
  ["Helldivers 2", 0.72, 0.28, 108, false, "Ultra"],
  ["Elden Ring", 0.76, 0.24, 96, false, "60 FPS Cap In-Game"],
];

const RES_MULTIPLIERS = {
  "1080p": { gpu: 1.48, cpu: 1.0, gpu_weight_shift: -0.14 },
  "1440p": { gpu: 1.0, cpu: 1.0, gpu_weight_shift: 0.0 },
  "4K": { gpu: 0.54, cpu: 1.02, gpu_weight_shift: 0.18 },
};


function roundPsuWattage(watts) {
  const tiers = [450, 500, 550, 600, 650, 750, 850, 1000, 1200, 1300, 1600];
  for (const t of tiers) {
    if (t >= watts) return t;
  }
  return 1600;
}

export function analyzeCompatibility(resolvedParts, usedMode = false) {
  const cpu = resolvedParts.cpu || null;
  const gpu = resolvedParts.gpu || null;
  const mobo = resolvedParts.motherboard || null;
  const ram = resolvedParts.ram || null;
  const storage = resolvedParts.storage || null;
  const extraStorage = Array.isArray(resolvedParts.extra_storage) ? resolvedParts.extra_storage.filter(Boolean) : [];
  const psu = resolvedParts.psu || null;
  const pcCase = resolvedParts.case || null;
  const cooler = resolvedParts.cooler || null;

  const issues = [];
  const addIssue = (severity, category, title, detail, slots) => {
    issues.push({ severity, category, title, detail, affected_slots: slots });
  };

  // 1. CPU <-> Motherboard
  if (cpu && mobo) {
    const cpuSock = String(cpu.specs?.socket || "");
    const moboSock = String(mobo.specs?.socket || "");
    if (cpuSock && moboSock && cpuSock !== moboSock) {
      addIssue(
        "error",
        "Socket",
        `Socket Mismatch: ${cpuSock} vs ${moboSock}`,
        `${cpu.name} uses socket ${cpuSock}, which does not fit ${mobo.name} (${moboSock}).`,
        ["cpu", "motherboard"]
      );
    } else {
      const biosNote = String(cpu.specs?.bios_note || "");
      const chipset = String(mobo.specs?.chipset || "");
      const hasFlashback = Boolean(mobo.specs?.bios_flashback);
      if (
        biosNote &&
        ((biosNote.includes("9000") && ["B650", "B650E", "X670", "X670E", "A620"].includes(chipset)) ||
          (biosNote.includes("0x12B") && ["B760", "Z790", "H610", "B660"].includes(chipset)))
      ) {
        const fbTxt = hasFlashback
          ? "This board includes BIOS Flashback for easy USB updating."
          : "Confirm the board ships with an updated BIOS or borrow a supported CPU to flash.";
        addIssue("warning", "BIOS", `BIOS Update Check (${chipset})`, `${biosNote} ${fbTxt}`, ["cpu", "motherboard"]);
      }
    }
    const cpuMaxW = Number(cpu.specs?.max_power_w || cpu.tdp_watts || 65);
    const vrmTier = String(mobo.specs?.vrm_tier || "B");
    if (cpuMaxW >= 200 && vrmTier === "C") {
      addIssue(
        "warning",
        "VRM",
        "Entry-Level VRM with High-Power CPU",
        `${cpu.name} can pull up to ${cpuMaxW}W, which may thermally throttle on ${mobo.name} (${vrmTier}-tier VRM).`,
        ["cpu", "motherboard"]
      );
    }
  }

  // 2. Motherboard <-> RAM
  if (mobo && ram) {
    const moboDdr = String(mobo.specs?.ddr_type || "");
    const ramDdr = String(ram.specs?.ddr_type || "");
    if (moboDdr && ramDdr && moboDdr !== ramDdr) {
      addIssue(
        "error",
        "Memory",
        `RAM Type Mismatch: ${ramDdr} on ${moboDdr} Board`,
        `${mobo.name} requires ${moboDdr} memory, but ${ram.name} is ${ramDdr}.`,
        ["motherboard", "ram"]
      );
    }
    const ramSticks = Number(ram.specs?.sticks || 2);
    const ramSlots = Number(mobo.specs?.ram_slots || 4);
    if (ramSticks > ramSlots) {
      addIssue(
        "error",
        "Memory",
        "Not Enough RAM Slots",
        `${ram.name} has ${ramSticks} DIMMs, but ${mobo.name} only has ${ramSlots} slots.`,
        ["motherboard", "ram"]
      );
    }
    if (ramSticks === 1 && ["DDR4", "DDR5"].includes(ramDdr)) {
      addIssue(
        "info",
        "Memory",
        "Single-Channel RAM Configuration",
        "Using a single stick halves memory bandwidth. Consider a 2-stick dual-channel kit for better gaming 1% lows.",
        ["ram"]
      );
    }
  }

  if (cpu && ram) {
    const cpuDdrSup = (cpu.specs?.ddr_support || []).map((x) => String(x).toUpperCase());
    const ramDdr = String(ram.specs?.ddr_type || "").toUpperCase();
    if (cpuDdrSup.length && ramDdr && !cpuDdrSup.includes(ramDdr)) {
      addIssue(
        "error",
        "Memory",
        `CPU Does Not Support ${ramDdr}`,
        `${cpu.name} only supports ${cpuDdrSup.join("/")} memory.`,
        ["cpu", "ram"]
      );
    }
  }

  // 3. CPU Cooler
  if (cpu && !cooler) {
    if (!cpu.specs?.included_cooler) {
      addIssue(
        "error",
        "Cooling",
        "CPU Cooler Required",
        `${cpu.name} does not ship with a stock cooler in the box. Add an Air or AIO cooler.`,
        ["cpu", "cooler"]
      );
    } else {
      addIssue(
        "info",
        "Cooling",
        "Using Boxed Stock Cooler",
        `${cpu.name} includes a stock cooler. It works fine at stock settings, though an aftermarket tower runs quieter.`,
        ["cpu"]
      );
    }
  }

  if (cpu && cooler) {
    const cpuSock = String(cpu.specs?.socket || "");
    const cSockets = (cooler.specs?.sockets || []).map(String);
    if (cpuSock && cSockets.length && !cSockets.includes(cpuSock)) {
      addIssue(
        "error",
        "Cooling",
        `Cooler Missing ${cpuSock} Bracket`,
        `${cooler.name} does not list support for socket ${cpuSock}.`,
        ["cpu", "cooler"]
      );
    }
    const cpuMaxW = Number(cpu.specs?.max_power_w || cpu.tdp_watts || 65);
    const capW = Number(cooler.specs?.tdp_capacity_w || 150);
    if (capW + 35 < cpuMaxW) {
      addIssue(
        "error",
        "Cooling",
        "Insufficient Cooling Capacity",
        `${cooler.name} is rated for ~${capW}W while ${cpu.name} can hit ${cpuMaxW}W under load.`,
        ["cpu", "cooler"]
      );
    } else if (capW < cpuMaxW) {
      addIssue(
        "warning",
        "Cooling",
        "Tight Thermal Headroom",
        `${cooler.name} (~${capW}W) is close to ${cpu.name}'s ${cpuMaxW}W peak. Expect higher fan speeds under heavy multi-core loads.`,
        ["cpu", "cooler"]
      );
    }
  }

  // 4. Physical Clearances
  const gpuLen = Number(gpu?.specs?.length_mm || 0);
  const caseMaxGpu = Number(pcCase?.specs?.max_gpu_mm || 0);
  const gpuMargin = gpu && pcCase && caseMaxGpu > 0 ? caseMaxGpu - gpuLen : null;
  let gpuFit = "ok";
  if (gpu && pcCase && gpuLen && caseMaxGpu) {
    if (gpuLen > caseMaxGpu) {
      gpuFit = "fail";
      addIssue(
        "error",
        "Clearance",
        `GPU Too Long (${gpuLen}mm > ${caseMaxGpu}mm)`,
        `${gpu.name} (${gpuLen}mm) exceeds ${pcCase.name}'s maximum GPU clearance (${caseMaxGpu}mm) by ${gpuLen - caseMaxGpu}mm.`,
        ["gpu", "case"]
      );
    } else if (gpuMargin !== null && gpuMargin < 15) {
      gpuFit = "tight";
      addIssue(
        "warning",
        "Clearance",
        `Tight GPU Clearance (${gpuMargin}mm margin)`,
        `${gpu.name} leaves only ${gpuMargin}mm before the front fans/panel in ${pcCase.name}.`,
        ["gpu", "case"]
      );
    }
  }

  const coolerType = cooler ? String(cooler.specs?.type || "Air") : "";
  const coolerH = Number(cooler?.specs?.height_mm || 0);
  const radSize = Number(cooler?.specs?.rad_size_mm || 0);
  const caseMaxCooler = Number(pcCase?.specs?.max_cooler_mm || 0);
  const caseRads = (pcCase?.specs?.rad_support || []).map(String);
  const coolerMargin = cooler && pcCase && coolerType === "Air" && caseMaxCooler > 0 ? caseMaxCooler - coolerH : null;
  let coolerFit = "ok";
  let radFit = "ok";

  if (cooler && pcCase) {
    if (coolerType === "Air" && coolerH && caseMaxCooler) {
      if (coolerH > caseMaxCooler) {
        coolerFit = "fail";
        addIssue(
          "error",
          "Clearance",
          `CPU Cooler Too Tall (${coolerH}mm > ${caseMaxCooler}mm)`,
          `${cooler.name} (${coolerH}mm) will hit the side panel of ${pcCase.name} (${caseMaxCooler}mm max).`,
          ["cooler", "case"]
        );
      } else if (coolerMargin !== null && coolerMargin < 5) {
        coolerFit = "tight";
        addIssue(
          "warning",
          "Clearance",
          `Tight Cooler Height (${coolerMargin}mm margin)`,
          `${cooler.name} leaves only ${coolerMargin}mm to the side panel of ${pcCase.name}.`,
          ["cooler", "case"]
        );
      }
    } else if (coolerType === "AIO" && radSize) {
      if (!caseRads.includes(String(radSize))) {
        radFit = "fail";
        const supTxt = caseRads.length ? caseRads.map((r) => `${r}mm`).join(", ") : "no AIO radiators";
        addIssue(
          "error",
          "Clearance",
          `${radSize}mm Radiator Not Supported`,
          `${cooler.name} requires a ${radSize}mm mount, but ${pcCase.name} only supports ${supTxt}.`,
          ["cooler", "case"]
        );
      }
    }
  }

  const ramH = ram ? Number(ram.specs?.height_mm || 34) : 0;
  const coolerRamClear = cooler ? Number(cooler.specs?.ram_clearance_mm || 99) : 99;
  let ramFit = "ok";
  if (ram && cooler && coolerType === "Air" && ramH > coolerRamClear) {
    ramFit = "tight";
    addIssue(
      "warning",
      "Clearance",
      `Tall RAM Under Dual-Tower Cooler (${ramH}mm > ${coolerRamClear}mm)`,
      `${ram.name} (${ramH}mm tall) may require raising the front fan of ${cooler.name}.`,
      ["ram", "cooler"]
    );
  }

  // 5. Motherboard <-> Case form factor
  const moboFf = String(mobo?.specs?.form_factor || "");
  const caseFfs = (pcCase?.specs?.form_factors || []).map(String);
  let moboFit = "ok";
  if (mobo && pcCase && moboFf && caseFfs.length && !caseFfs.includes(moboFf)) {
    moboFit = "fail";
    addIssue(
      "error",
      "Form Factor",
      `Motherboard Won't Fit Case (${moboFf})`,
      `${pcCase.name} supports ${caseFfs.join(", ")} boards, not ${moboFf} (${mobo.name}).`,
      ["motherboard", "case"]
    );
  }

  // 6. PSU <-> Case form factor
  const psuFf = psu ? String(psu.specs?.form_factor || "ATX") : "";
  const casePsuFf = pcCase ? String(pcCase.specs?.psu_form_factor || "ATX") : "";
  let psuFit = "ok";
  if (psu && pcCase && psuFf && casePsuFf) {
    if (casePsuFf === "SFX" && psuFf === "ATX") {
      psuFit = "fail";
      addIssue(
        "error",
        "Form Factor",
        "ATX PSU Won't Fit SFF/ITX Case",
        `${pcCase.name} requires an SFX/SFX-L power supply, not full-size ATX (${psu.name}).`,
        ["psu", "case"]
      );
    } else if (casePsuFf === "ATX" && (psuFf === "SFX" || psuFf === "SFX-L")) {
      psuFit = "tight";
      addIssue(
        "info",
        "Form Factor",
        "SFX PSU in ATX Case",
        `${psu.name} works in ${pcCase.name} using an SFX-to-ATX bracket (usually included).`,
        ["psu", "case"]
      );
    }
  }

  // 7. Storage M.2 & PCIe
  const allStorage = [...(storage ? [storage] : []), ...extraStorage];
  const m2Count = allStorage.filter((s) => String(s.specs?.form_factor || "").includes("M.2")).length;
  if (mobo && m2Count > 0) {
    const m2Slots = Number(mobo.specs?.m2_slots || 2);
    if (m2Count > m2Slots) {
      addIssue("error", "Storage", `Too Many M.2 Drives (${m2Count} > ${m2Slots})`, `${mobo.name} only provides ${m2Slots} M.2 NVMe slots.`, ["storage", "motherboard"]);
    }
    const moboPcie = Number(mobo.specs?.pcie_gen || 4);
    for (const s of allStorage) {
      if (String(s.specs?.interface || "").includes("Gen5") && moboPcie < 5) {
        addIssue("info", "Bandwidth", "Gen5 NVMe Running at Gen4 Speed", `${s.name} will run at ~7,000 MB/s on ${mobo.name}'s PCIe ${moboPcie}.0 M.2 slot.`, ["storage", "motherboard"]);
      }
    }
  }

  if (gpu && mobo) {
    if (Number(gpu.specs?.pcie_lanes || 16) <= 8 && Number(mobo.specs?.pcie_gen || 4) <= 3) {
      addIssue("warning", "Bandwidth", "PCIe 3.0 x8 GPU Bandwidth Bottleneck", `${gpu.name} uses an x8 interface and loses 5–12% FPS on PCIe 3.0 boards.`, ["gpu", "motherboard"]);
    }
  }

  // 8. Display output
  if (cpu && !gpu && !cpu.specs?.igpu) {
    addIssue("warning", "Display", "No Display Output (No iGPU / No GPU)", `${cpu.name} has no integrated graphics. Add a dedicated GPU for video output.`, ["cpu", "gpu"]);
  }

  // 9. Power & ATX 3.0 Transient Spikes
  const cpuTdp = cpu ? Number(cpu.tdp_watts || 65) : 0;
  const cpuMaxW = cpu ? Number(cpu.specs?.max_power_w || cpuTdp * 1.25) : 0;
  const gpuTdp = gpu ? Number(gpu.tdp_watts || 0) : 0;
  const gpuSpike = gpu ? Number(gpu.specs?.transient_spike_w || gpuTdp * 1.5) : 0;
  const restW = 55 + allStorage.length * 6 + (ram ? Number(ram.specs?.sticks || 2) * 5 : 10) + (coolerType === "AIO" ? 10 : 5);

  const idleW = Math.round(35 + cpuTdp * 0.18 + gpuTdp * 0.08 + allStorage.length * 2);
  const gamingLoadW = Math.round(restW + cpuTdp * 0.85 + gpuTdp * 0.96);
  const peakLoadW = Math.round(restW + cpuMaxW + gpuTdp);
  const transientSpikeW = Math.round(restW + cpuMaxW + gpuSpike);
  const recommendedPsuW = roundPsuWattage(Math.max(peakLoadW * 1.32, transientSpikeW * 1.08));

  const selectedPsuW = psu ? Number(psu.specs?.wattage || 0) : 0;
  const headroomPct = selectedPsuW ? Math.round(((selectedPsuW - gamingLoadW) / Math.max(selectedPsuW, 1)) * 1000) / 10 : 0;
  const atxV = psu ? String(psu.specs?.atx_version || "2.x") : "2.x";
  const atx3Ready = atxV === "3.0" || atxV === "3.1";
  const has12v = Boolean(psu?.specs?.has_12vhpwr);
  const gpuConn = String(gpu?.specs?.power_connector || "");
  const psuTier = String(psu?.specs?.tier || "C");

  let efficiencyZone = "No PSU Selected";
  let connectorStatus = "OK";
  if (psu) {
    const loadRatio = gamingLoadW / Math.max(selectedPsuW, 1);
    if (selectedPsuW < peakLoadW) {
      efficiencyZone = "Underpowered";
      addIssue(
        "error",
        "Power",
        `PSU Underpowered (${selectedPsuW}W < ${peakLoadW}W peak)`,
        `Peak sustained load is ~${peakLoadW}W (transient spikes ~${transientSpikeW}W). Upgrade to at least a ${recommendedPsuW}W PSU.`,
        ["psu", "gpu"]
      );
    } else if (selectedPsuW < recommendedPsuW) {
      efficiencyZone = "High Load";
      addIssue(
        "warning",
        "Power",
        `Tight PSU Headroom (${selectedPsuW}W vs ${recommendedPsuW}W rec.)`,
        `System works, but gaming load sits at ${Math.floor(loadRatio * 100)}% of rated capacity. ${recommendedPsuW}W is recommended.`,
        ["psu"]
      );
    } else if (loadRatio <= 0.42 && selectedPsuW >= 850) {
      efficiencyZone = "Oversized (Extra Headroom)";
    } else {
      efficiencyZone = "Optimal (50-75% Load)";
    }

    if (gpuConn === "12V-2x6" || gpuConn === "12VHPWR") {
      if (has12v) {
        connectorStatus = `Native ${gpuConn} cable included`;
      } else {
        connectorStatus = "Requires 2-3x 8-pin to 12VHPWR adapter";
        addIssue(
          "warning",
          "Power",
          `Non-ATX 3.x PSU with ${gpuConn} GPU`,
          `${gpu.name} uses a ${gpuConn} connector. ${psu.name} lacks a native cable — use the included adapter or an ATX 3.1 PSU.`,
          ["psu", "gpu"]
        );
      }
    }
    if (gpuTdp >= 280 && !atx3Ready) {
      addIssue(
        "warning",
        "Power",
        "Transient Spike Advisory (ATX 2.x PSU)",
        `High-power GPUs (${gpuTdp}W TDP) can briefly spike to ~${gpuSpike}W. ATX 3.0/3.1 PSUs handle 2x excursions reliably.`,
        ["psu", "gpu"]
      );
    }
    if (gpuTdp >= 220 && psuTier === "C") {
      addIssue(
        "warning",
        "Power",
        "Entry-Tier PSU with Mid/High-End GPU",
        `${psu.name} is C-tier. Consider an A/B-tier 80+ Gold unit for ripple suppression and long-term reliability.`,
        ["psu"]
      );
    }
  }

  if (usedMode && (psu || storage)) {
    const risky = [...(psu ? ["PSU"] : []), ...(storage ? ["SSD/Storage"] : [])];
    addIssue(
      "info",
      "Used Market",
      `Buy ${risky.join(" & ")} New if Possible`,
      "Used CPUs, GPUs, cases, and RAM offer great value, but PSUs and NVMe SSDs carry wear/warranty risks.",
      [...(psu ? ["psu"] : []), ...(storage ? ["storage"] : [])]
    );
  }

  // 11. Thermals & Acoustics
  const airflowScore = pcCase ? Number(pcCase.specs?.airflow_score || 7) : 7;
  const coolerCap = cooler ? Number(cooler.specs?.tdp_capacity_w || 120) : 95;
  const coolerNoise = cooler ? Number(cooler.specs?.noise_dba || 30) : 32;
  const cpuLoadRatio = Math.min(1.3, cpuMaxW / Math.max(coolerCap, 65));
  const estCpuTemp = Math.round(Math.min(97, Math.max(50, 44 + cpuLoadRatio * 28 + (9 - airflowScore) * 2.1)) * 10) / 10;
  const gpuHeatFactor = gpuTdp ? Math.min(1.2, gpuTdp / 350) : 0;
  const estGpuTemp = gpu ? Math.round(Math.min(89, Math.max(45, 52 + gpuHeatFactor * 20 + (9 - airflowScore) * 2.4)) * 10) / 10 : 0;
  const estNoiseDba = Math.round(Math.min(46, Math.max(21, coolerNoise + (cpuLoadRatio - 0.5) * 6 + gpuHeatFactor * 5 - (airflowScore - 7) * 0.8)) * 10) / 10;
  const airflowGrade = airflowScore >= 10 ? "S" : airflowScore >= 8 ? "A" : airflowScore >= 6 ? "B" : "C";
  const heatBtu = Math.round(gamingLoadW * 3.412);

  // 12. Aesthetics
  const styledSlots = ["gpu", "motherboard", "ram", "case", "cooler", "psu"];
  const colors = {};
  let rgbCount = 0;
  let presentStyled = 0;
  for (const sl of styledSlots) {
    const pt = resolvedParts[sl];
    if (!pt) continue;
    presentStyled += 1;
    const c = String(pt.color || "black").toLowerCase();
    colors[c] = (colors[c] || 0) + 1;
    if (pt.has_rgb) rgbCount += 1;
  }
  let domTheme = "None";
  let cohesion = 100;
  let mismatches = [];
  if (presentStyled > 0) {
    const sortedCols = Object.entries(colors).sort((a, b) => b[1] - a[1]);
    const [domColor, domCount] = sortedCols[0];
    cohesion = Math.round((domCount / presentStyled) * 100);
    if (domColor === "white" && cohesion >= 65) domTheme = "All-White Studio";
    else if (domColor === "wood") domTheme = "Wood / Minimalist";
    else if (rgbCount >= 3 && domColor === "black") domTheme = "RGB Showcase";
    else if (domColor === "black" && rgbCount <= 1 && cohesion >= 75) domTheme = "Stealth Black";
    else if (cohesion >= 70) domTheme = `${domColor.charAt(0).toUpperCase()}${domColor.slice(1)} Theme`;
    else domTheme = "Mixed Aesthetic";
    mismatches = styledSlots
      .filter((sl) => resolvedParts[sl] && String(resolvedParts[sl].color || "black").toLowerCase() !== domColor)
      .map((sl) => `${sl.toUpperCase()}: ${resolvedParts[sl].color}`);
  }

  const errCount = issues.filter((i) => i.severity === "error").length;
  const warnCount = issues.filter((i) => i.severity === "warning").length;
  const status = errCount > 0 ? "error" : warnCount > 0 ? "warning" : "ok";
  const score = Math.max(0, Math.min(100, 100 - errCount * 25 - warnCount * 7));

  return {
    status,
    score,
    error_count: errCount,
    warning_count: warnCount,
    issues,
    clearances: {
      gpu_length_mm: gpuLen,
      case_max_gpu_mm: caseMaxGpu,
      gpu_margin_mm: gpuMargin,
      gpu_fit: gpuFit,
      cooler_type: coolerType,
      cooler_height_mm: coolerH,
      case_max_cooler_mm: caseMaxCooler,
      cooler_margin_mm: coolerMargin,
      cooler_fit: coolerFit,
      rad_size_mm: radSize,
      case_rad_support: caseRads,
      rad_fit: radFit,
      ram_height_mm: ramH,
      cooler_ram_clearance_mm: coolerRamClear,
      ram_fit: ramFit,
      mobo_form_factor: moboFf,
      case_form_factors: caseFfs,
      mobo_fit: moboFit,
      psu_form_factor: psuFf,
      case_psu_support: casePsuFf,
      psu_fit: psuFit,
    },
    power: {
      idle_w: idleW,
      gaming_load_w: gamingLoadW,
      peak_load_w: peakLoadW,
      transient_spike_w: transientSpikeW,
      recommended_psu_w: recommendedPsuW,
      selected_psu_w: selectedPsuW,
      headroom_pct: headroomPct,
      efficiency_zone: efficiencyZone,
      atx3_ready: atx3Ready,
      connector_status: connectorStatus,
    },
    thermals_acoustics: {
      estimated_cpu_temp_c: estCpuTemp,
      estimated_gpu_temp_c: estGpuTemp,
      estimated_noise_dba: estNoiseDba,
      airflow_grade: airflowGrade,
      airflow_score: airflowScore,
      heat_output_btu: heatBtu,
    },
    aesthetics: {
      dominant_theme: domTheme,
      cohesion_score: cohesion,
      mismatches,
      rgb_count: rgbCount,
    },
  };
}

export function analyzePerformance(resolvedParts, totalCostDisplay = 0, resolution = "1440p", upscaling = "off", frameGen = false) {
  const cpu = resolvedParts.cpu || null;
  const gpu = resolvedParts.gpu || null;
  const ram = resolvedParts.ram || null;
  const storage = resolvedParts.storage || null;

  const res = RES_MULTIPLIERS[resolution] ? resolution : "1440p";
  const cpuPerf = Number(cpu?.perf_score || 0);
  const cpuWork = Number(cpu?.work_score || 0);
  const gpuPerf = Number(gpu?.perf_score || 0);
  const gpuWork = Number(gpu?.work_score || 0);
  const gpuRt = Number(gpu?.specs?.rt_score || gpuPerf);
  const gpuVram = Number(gpu?.specs?.vram_gb || 0);
  const gpuBw = Number(gpu?.specs?.bandwidth_gbps || 300);
  const gpuArch = String(gpu?.specs?.vendor_arch || "");
  const gpuAi = Number(gpu?.specs?.cuda_ai_score || gpuPerf * 0.7);

  let ramMult = 1.0;
  if (ram) {
    const sticks = Number(ram.specs?.sticks || 2);
    const ddr = String(ram.specs?.ddr_type || "DDR4");
    if (sticks === 1) ramMult *= 0.89;
    else if (ddr === "DDR5") ramMult *= 1.03;
  }

  let upMult = 1.0;
  if (upscaling === "quality") upMult = gpuArch.includes("nvidia") ? 1.32 : 1.26;
  else if (upscaling === "balanced") upMult = gpuArch.includes("nvidia") ? 1.48 : 1.40;

  let fgMult = 1.0;
  let fgSupported = false;
  if (frameGen && gpu) {
    fgSupported = true;
    if (gpuArch === "nvidia_50") fgMult = 1.75;
    else if (["nvidia_40", "amd_9000", "amd_7000"].includes(gpuArch)) fgMult = 1.55;
    else fgMult = 1.25;
  }

  const calcFps = (resKey) => {
    if (!gpu || !cpu) return [];
    const rm = RES_MULTIPLIERS[resKey];
    return GAMES_BENCH.map(([name, gwBase, , baseFps, rtHeavy, note]) => {
      const gScore = rtHeavy ? gpuRt * 0.65 + gpuPerf * 0.35 : gpuPerf;
      const gpuCap = (gScore / 600) * baseFps * rm.gpu * upMult;
      const cpuCap = ((cpuPerf * ramMult) / 760) * baseFps * rm.cpu * (rtHeavy ? 1.15 : 1.28);
      const gw = Math.max(0.15, Math.min(0.95, gwBase + rm.gpu_weight_shift));
      const cw = 1.0 - gw;
      const raw = Math.min(gpuCap, cpuCap) * 0.72 + (gpuCap * gw + cpuCap * cw) * 0.28;
      const fps = raw * fgMult;
      const low1 = fps * (rtHeavy ? 0.76 : 0.72) * (ram && Number(ram.specs?.sticks || 2) === 1 ? 0.94 : 1.0);
      return {
        game: name,
        fps: Math.round(Math.max(15, fps)),
        low_1pct: Math.round(Math.max(10, low1)),
        note,
        rt_heavy: rtHeavy,
        capped_60: name.includes("Elden Ring"),
      };
    });
  };

  const gamesActive = calcFps(res);
  const games1080 = calcFps("1080p");
  const games1440 = calcFps("1440p");
  const games4k = calcFps("4K");
  const avg = (list) => (list.length ? Math.round((list.reduce((s, g) => s + g.fps, 0) / list.length) * 10) / 10 : 0);

  const avg1080 = avg(games1080);
  const avg1440 = avg(games1440);
  const avg4k = avg(games4k);
  const avgActive = avg(gamesActive);

  let bnSide = "incomplete";
  let bnPct = 0;
  let bnText = "Select both a CPU and GPU to analyze bottlenecks.";
  if (cpu && gpu) {
    const gpuDemandFactor = res === "1080p" ? 1.18 : res === "1440p" ? 0.96 : 0.72;
    const ratio = (cpuPerf * ramMult) / Math.max(gpuPerf * gpuDemandFactor, 1);
    if (ratio < 0.86) {
      bnSide = "cpu";
      bnPct = Math.round(Math.min(68, (1 - ratio) * 78) * 10) / 10;
      bnText = `CPU Bottleneck at ${res}: ${cpu.name} holds back ${gpu.name} in CPU-heavy scenes.`;
    } else if (ratio > 1.38) {
      bnSide = "gpu";
      bnPct = Math.round(Math.min(65, (ratio - 1.15) * 38) * 10) / 10;
      bnText = `GPU-Bound at ${res}: ideal for AAA visuals — upgrading the GPU yields the biggest FPS jump.`;
    } else {
      bnSide = "balanced";
      bnPct = Math.round(Math.abs(ratio - 1.05) * 14 * 10) / 10;
      bnText = `Well Balanced at ${res}: CPU and GPU complement each other cleanly.`;
    }
  }

  const costPerFps = totalCostDisplay > 0 && avgActive > 0 ? Math.round((totalCostDisplay / Math.max(avgActive, 1)) * 100) / 100 : 0;
  const cbSingle = cpu ? Math.round(cpuPerf * 1.42 + Number(cpu.specs?.boost_ghz || 4.5) * 180) : 0;
  const cbMulti = cpu ? Math.round(cpuWork * 36.5) : 0;
  const blenderGpu = gpu ? Math.round(gpuWork * 8.4 * (gpuArch.includes("nvidia") ? 1.35 : 0.85)) : 0;
  const ssdBonus = storage && String(storage.specs?.interface || "").includes("Gen5") ? 1.08 : 1.0;
  const video4k = cpu || gpu ? Math.round((cpuWork * 0.45 + gpuWork * 0.55) * 1.35 * ssdBonus) : 0;

  const llmModels = [
    ["Llama 3.1 8B (Q4_K_M)", 6.2],
    ["Qwen 2.5 14B (Q4_K_M)", 10.5],
    ["DeepSeek / Qwen 32B (Q4)", 20.5],
    ["Llama 3.3 70B (Q4_K_M)", 42.0],
  ];
  const cudaBonus = gpuArch.includes("nvidia") ? 1.18 : gpuArch.includes("amd") ? 0.86 : 0.78;
  const llmMatrix = llmModels.map(([model, vramReq]) => {
    if (!gpu) return { model, vram_gb: vramReq, fit: "No GPU", tok_s: 0, status: "error" };
    if (gpuVram >= vramReq) {
      const tok = Math.round(Math.min(220, Math.max(12, (gpuBw / Math.max(vramReq * 0.82, 1)) * 0.72 * cudaBonus)) * 10) / 10;
      return { model, vram_gb: vramReq, fit: "Fits in VRAM", tok_s: tok, status: "ok" };
    }
    if (gpuVram >= vramReq * 0.6) {
      const tok = Math.round(Math.max(4.5, (gpuBw / Math.max(vramReq, 1)) * 0.2 * cudaBonus) * 10) / 10;
      return { model, vram_gb: vramReq, fit: "Partial RAM Offload", tok_s: tok, status: "warning" };
    }
    return { model, vram_gb: vramReq, fit: "CPU Offload (Slow)", tok_s: Math.round(Math.max(1.2, cpuWork / 220) * 10) / 10, status: "error" };
  });

  const tierRating =
    gpuPerf >= 800
      ? "Enthusiast 4K / AI"
      : gpuPerf >= 600
        ? "High-End 1440p / 4K"
        : gpuPerf >= 460
          ? "Sweet-Spot 1440p"
          : gpuPerf >= 310
            ? "Strong 1080p High-FPS"
            : "Entry 1080p";

  return {
    resolution: res,
    upscaling,
    frame_gen: frameGen,
    fg_supported: fgSupported,
    bottleneck: { side: bnSide, percent: bnPct, message: bnText },
    avg_fps: { "1080p": avg1080, "1440p": avg1440, "4K": avg4k, active: avgActive },
    cost_per_fps: costPerFps,
    games: gamesActive,
    workloads: {
      cinebench_single: cbSingle,
      cinebench_multi: cbMulti,
      blender_gpu: blenderGpu,
      video_4k_score: video4k,
      ai_score: Math.round(gpuAi),
    },
    llm_matrix: llmMatrix,
    tier_rating: tierRating,
  };
}

