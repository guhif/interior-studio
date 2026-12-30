import * as THREE from 'three';
import { GLTFLoader } from '/vendor/loaders/GLTFLoader.js';

// ------------------------- Coordinate Conversion (exact round-trip with Blender Z-up mm!) -------------------------
// Blender Z-up meters (X, Y, Z) -> glTF/Three.js Y-up meters (x = X, y = Z, z = -Y)
function mmToThree(mm) {
  return new THREE.Vector3(mm[0] / 1000.0, mm[2] / 1000.0, -mm[1] / 1000.0);
}
function threeToMm(vec) {
  return [
    Math.round(vec.x * 1000.0),
    Math.round(-vec.z * 1000.0),
    Math.round(vec.y * 1000.0),
  ];
}

// ------------------------- App State -------------------------
const state = {
  api: null,
  sceneHash: null,
  mode: 'select',          // 'select' | 'walk' | 'dollhouse' | 'ruler'
  addMoreMode: false,
  selected: [],            // [{ kind, id, slot, whole_object }]
  focusedIndex: -1,
  actionHint: '',
  activeCamId: null,
  roomRoot: null,
  allMeshes: [],
  ceilingMeshes: [],
  floorMeshes: [],
  roomCenter: new THREE.Vector3(1.8, 1.0, -3.2),
  // Camera rig
  eyeHeight: 1.48,
  camPos: new THREE.Vector3(1.7, 1.48, -3.8),
  targetCamPos: new THREE.Vector3(1.7, 1.48, -3.8),
  yaw: 0,                  // radians around Y (0 looks toward -Z, i.e., +Y North in room)
  pitch: -0.06,
  // Dollhouse orbit rig
  orbitTarget: new THREE.Vector3(1.8, 0.8, -3.2),
  orbitYaw: 0.65,
  orbitPitch: 0.82,
  orbitDist: 8.8,
  targetOrbitDist: 8.8,
  lastFrameTime: 0,
  // Smooth transition
  anim: null,
  // Ruler measurements
  rulerStart: null,
  rulerMeasurements: [],   // [{ a: Vector3, b: Vector3, line, pinA, pinB, labelEl }]
  rulerLiveLine: null,
  rulerLiveLabel: null,
};

// ------------------------- Three.js Scene Setup -------------------------
const canvas = document.getElementById('scene-canvas');
const renderer = new THREE.WebGLRenderer({
  canvas,
  antialias: true,
  preserveDrawingBuffer: true, // Needed for clean canvas snapshot on "Передать агенту"!
  powerPreference: 'default',
});
renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
renderer.setSize(window.innerWidth, window.innerHeight);
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.06;
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFSoftShadowMap;

const scene = new THREE.Scene();
scene.background = new THREE.Color(0xdbe5ef);

// Offline procedural PMREM Studio RoomEnvironment for crisp PBR reflections on metal, glass, leather & wood!
function buildStudioEnvironment(ren) {
  const envScene = new THREE.Scene();
  envScene.background = new THREE.Color(0x9fb2c4);
  const boxGeo = new THREE.BoxGeometry(1, 1, 1);
  const addPanel = (pos, scale, color, intensity = 1.0) => {
    const mat = new THREE.MeshBasicMaterial({ color: new THREE.Color(color).multiplyScalar(intensity) });
    const m = new THREE.Mesh(boxGeo, mat);
    m.position.set(...pos);
    m.scale.set(...scale);
    envScene.add(m);
  };
  // Bright cool daylight window bounce + warm overhead studio softboxes + warm neutral floor bounce
  addPanel([-8, 3.5, 0], [0.4, 6, 12], 0xf0f6ff, 4.2);
  addPanel([0, 7.5, 0], [10, 0.3, 10], 0xfff8ee, 2.4);
  addPanel([8, 2.5, 0], [0.4, 5, 10], 0xece6dc, 1.3);
  addPanel([0, 2.5, 8], [10, 5, 0.4], 0xe5e0d8, 1.2);
  addPanel([0, 2.5, -8], [10, 5, 0.4], 0xe5e0d8, 1.1);
  addPanel([0, -4.5, 0], [14, 0.4, 14], 0xbdb3a4, 0.85);
  const pmrem = new THREE.PMREMGenerator(ren);
  const rt = pmrem.fromScene(envScene, 0.045);
  pmrem.dispose();
  boxGeo.dispose();
  return rt.texture;
}
scene.environment = buildStudioEnvironment(renderer);

function hFovToVFov(hFovDeg, aspect) {
  const hRad = THREE.MathUtils.degToRad(hFovDeg);
  const vRad = 2 * Math.atan(Math.tan(hRad / 2) / Math.max(aspect, 0.5));
  return THREE.MathUtils.radToDeg(vRad);
}
function vFovToHFov(vFovDeg, aspect) {
  const vRad = THREE.MathUtils.degToRad(vFovDeg);
  const hRad = 2 * Math.atan(Math.tan(vRad / 2) * Math.max(aspect, 0.5));
  return THREE.MathUtils.radToDeg(hRad);
}

const camera = new THREE.PerspectiveCamera(
  hFovToVFov(68, window.innerWidth / window.innerHeight),
  window.innerWidth / window.innerHeight,
  0.06,
  60
);

// Sculpted architectural daylight + real-time soft shadows (no flat cartoon ambient wash!)
const hemi = new THREE.HemisphereLight(0xf3f7fc, 0xcabaa5, 0.68);
scene.add(hemi);

const sunDir = new THREE.DirectionalLight(0xfff4e2, 1.85);
sunDir.position.set(-4.5, 6.2, -3.5);
sunDir.castShadow = true;
sunDir.shadow.mapSize.set(2048, 2048);
sunDir.shadow.bias = -0.0005;
sunDir.shadow.normalBias = 0.025;
sunDir.shadow.camera.near = 0.5;
sunDir.shadow.camera.far = 26;
sunDir.shadow.camera.left = -8;
sunDir.shadow.camera.right = 8;
sunDir.shadow.camera.top = 8;
sunDir.shadow.camera.bottom = -8;
scene.add(sunDir);
scene.add(sunDir.target);

const fillKitchen = new THREE.PointLight(0xfff1dc, 1.4, 16.0, 1.5);
fillKitchen.position.set(1.5, 2.45, -3.9);
scene.add(fillKitchen);

const fillCorridor = new THREE.PointLight(0xfff3e2, 1.25, 14.0, 1.5);
fillCorridor.position.set(2.85, 2.45, -5.6);
scene.add(fillCorridor);

// Floor walking ring indicator
const walkRingGeo = new THREE.RingGeometry(0.14, 0.21, 32);
walkRingGeo.rotateX(-Math.PI / 2);
const walkRingMat = new THREE.MeshBasicMaterial({
  color: 0x247a57,
  transparent: true,
  opacity: 0.85,
  side: THREE.DoubleSide,
  depthWrite: false,
});
const walkRing = new THREE.Mesh(walkRingGeo, walkRingMat);
walkRing.visible = false;
scene.add(walkRing);

// Ruler group
const rulerGroup = new THREE.Group();
scene.add(rulerGroup);

const raycaster = new THREE.Raycaster();
const pointerNDC = new THREE.Vector2();
const gltfLoader = new GLTFLoader();

// ------------------------- Room Polygon Clamping (Never walk through walls!) -------------------------
function pointInPoly2D(x, y, poly) {
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const xi = poly[i][0], yi = poly[i][1];
    const xj = poly[j][0], yj = poly[j][1];
    const intersect = ((yi > y) !== (yj > y)) && (x < ((xj - xi) * (y - yi)) / ((yj - yi) || 1e-9) + xi);
    if (intersect) inside = !inside;
  }
  return inside;
}

function isPointSafeInsideRoom(posThree) {
  const poly = state.api?.room_polygon_mm;
  if (!poly || poly.length < 3) return true;
  const mm = threeToMm(posThree);
  const margin = 260;
  const dirs = [[0, 0], [margin, 0], [-margin, 0], [0, margin], [0, -margin]];
  return dirs.every(([dx, dy]) => pointInPoly2D(mm[0] + dx, mm[1] + dy, poly));
}

function clampInsideRoom(posThree, fallbackPos = null) {
  if (isPointSafeInsideRoom(posThree)) return posThree.clone();

  // If moving from a valid current position, try sliding gently along X or Z wall instead of jumping to center!
  if (fallbackPos && isPointSafeInsideRoom(fallbackPos)) {
    const slideX = new THREE.Vector3(posThree.x, posThree.y, fallbackPos.z);
    if (isPointSafeInsideRoom(slideX)) return slideX;
    const slideZ = new THREE.Vector3(fallbackPos.x, posThree.y, posThree.z);
    if (isPointSafeInsideRoom(slideZ)) return slideZ;
    return fallbackPos.clone();
  }

  // Fallback only if starting point itself was outside polygon (e.g. click-to-walk on edge)
  const poly = state.api?.room_polygon_mm;
  if (!poly || poly.length < 3) return posThree.clone();
  const mm = threeToMm(posThree);
  let cx = 0, cy = 0;
  for (const pt of poly) { cx += pt[0]; cy += pt[1]; }
  cx /= poly.length;
  cy /= poly.length;
  for (let t = 0.05; t <= 1.0; t += 0.05) {
    const cand = mmToThree([mm[0] + (cx - mm[0]) * t, mm[1] + (cy - mm[1]) * t, mm[2]]);
    if (isPointSafeInsideRoom(cand)) return cand;
  }
  return fallbackPos ? fallbackPos.clone() : posThree.clone();
}

// ------------------------- Camera Control & Smooth Transitions -------------------------
function getCameraLookTarget() {
  if (state.mode === 'dollhouse') {
    return state.orbitTarget.clone();
  }
  const dir = new THREE.Vector3(0, 0, -1).applyEuler(new THREE.Euler(state.pitch, state.yaw, 0, 'YXZ'));
  return state.camPos.clone().addScaledVector(dir, 2.5);
}

function applyCameraRig() {
  if (state.mode === 'dollhouse') {
    const r = state.orbitDist;
    const cp = Math.cos(state.orbitPitch);
    camera.position.set(
      state.orbitTarget.x + r * cp * Math.sin(state.orbitYaw),
      state.orbitTarget.y + r * Math.sin(state.orbitPitch),
      state.orbitTarget.z + r * cp * Math.cos(state.orbitYaw)
    );
    camera.lookAt(state.orbitTarget);
  } else {
    camera.position.copy(state.camPos);
    camera.rotation.order = 'YXZ';
    camera.rotation.y = state.yaw;
    camera.rotation.x = state.pitch;
    camera.rotation.z = 0;
  }
}

function startTransition(targetPos, targetLookAt, targetFov = 62, durationMs = 520) {
  const fromPos = camera.position.clone();
  const fromLook = getCameraLookTarget();
  const fromFov = camera.fov;
  state.anim = {
    t0: performance.now(),
    dur: durationMs,
    fromPos,
    fromLook,
    fromFov,
    toPos: targetPos.clone(),
    toLook: targetLookAt.clone(),
    toFov: targetFov,
  };
}

function syncRigFromPositionAndLook(pos, lookAt) {
  state.camPos.copy(pos);
  state.targetCamPos.copy(pos);
  const dir = lookAt.clone().sub(pos).normalize();
  state.yaw = Math.atan2(-dir.x, -dir.z);
  state.pitch = Math.max(-0.9, Math.min(0.85, Math.asin(Math.max(-1, Math.min(1, dir.y)))));
}

function jumpToPresetCamera(camSpec, animate = true) {
  if (!camSpec) return;
  if (state.mode === 'dollhouse') setMode('select', false);
  const pos = mmToThree(camSpec.position_mm);
  const tgt = mmToThree(camSpec.target_mm);
  const vFov = hFovToVFov(camSpec.fov_deg || 66, camera.aspect);
  state.activeCamId = camSpec.id;
  updateCameraBarActive();

  if (animate) {
    startTransition(pos, tgt, vFov, 550);
  } else {
    camera.fov = vFov;
    camera.updateProjectionMatrix();
    syncRigFromPositionAndLook(pos, tgt);
    applyCameraRig();
  }
}

// ------------------------- Mode Switching -------------------------
function setMode(newMode, triggerCamera = true) {
  state.mode = newMode;
  document.querySelectorAll('.mode-btn').forEach((b) => {
    b.classList.toggle('active', b.dataset.mode === newMode);
  });
  canvas.classList.remove('mode-walk', 'mode-ruler');
  if (newMode === 'walk') canvas.classList.add('mode-walk');
  if (newMode === 'ruler') canvas.classList.add('mode-ruler');

  // Toggle ceiling visibility in Dollhouse mode ("Снять потолок")
  const hideCeiling = (newMode === 'dollhouse');
  state.ceilingMeshes.forEach((m) => { m.visible = !hideCeiling; });

  walkRing.visible = false;
  document.getElementById('ruler-banner').classList.toggle('hidden', newMode !== 'ruler');
  if (newMode !== 'ruler') cancelLiveRuler();

  if (newMode === 'dollhouse' && triggerCamera) {
    state.anim = null;
    state.orbitTarget.copy(state.roomCenter);
    state.orbitYaw = 0.65;
    state.orbitPitch = 0.85;
    state.orbitDist = state.defaultOrbitDist || 8.4;
    state.targetOrbitDist = state.orbitDist;
    camera.fov = 46;
    camera.updateProjectionMatrix();
    applyCameraRig();
  } else if (newMode !== 'dollhouse' && triggerCamera && state.orbitDist > 0 && !state.activeCamId) {
    const fallback = state.api?.cameras?.find((c) => c.id === 'entry') || state.api?.cameras?.[0];
    if (fallback && camera.position.y > 2.3) jumpToPresetCamera(fallback, true);
  }
}

// ------------------------- Semantic Picking & Highlight -------------------------
function getMeshMeta(mesh) {
  let obj = mesh;
  while (obj) {
    if (obj.userData && obj.userData.hf_kind && obj.userData.hf_id) {
      return {
        kind: obj.userData.hf_kind,
        id: obj.userData.hf_id,
        slot: obj.userData.hf_slot || '',
        matId: obj.userData.hf_mat_id || '',
      };
    }
    obj = obj.parent;
  }
  return null;
}

function getEntityInfo(kind, id) {
  return state.api?.catalog_meta?.[kind]?.[id] || null;
}

function friendlyHoverText(meta) {
  if (!meta) return '';
  const ent = getEntityInfo(meta.kind, meta.id);
  const name = ent?.name || meta.id;
  const slotLabel = ent?.slots?.[meta.slot]?.label_ru || state.api?.slot_labels_ru?.[meta.slot] || '';
  return slotLabel ? `${name} · ${slotLabel}` : name;
}

let hoveredMeshKey = '';

function refreshHighlights() {
  for (const m of state.allMeshes) {
    const meta = getMeshMeta(m);
    if (!meta || !m.material) continue;
    const isSelected = state.selected.some((s) =>
      s.kind === meta.kind && s.id === meta.id && (s.whole_object || !s.slot || s.slot === meta.slot)
    );
    const isHovered = hoveredMeshKey && hoveredMeshKey === `${meta.kind}:${meta.id}:${meta.slot}`;

    if (!m.userData._origEmissive) {
      m.userData._origEmissive = m.material.emissive ? m.material.emissive.clone() : new THREE.Color(0x000000);
      m.userData._origEmissiveIntensity = m.material.emissiveIntensity ?? 1.0;
    }
    if (m.material.emissive) {
      if (isSelected) {
        m.material.emissive.setHex(0xd97706);
        m.material.emissiveIntensity = 0.36;
      } else if (isHovered) {
        m.material.emissive.setHex(0x247a57);
        m.material.emissiveIntensity = 0.22;
      } else {
        m.material.emissive.copy(m.userData._origEmissive);
        m.material.emissiveIntensity = m.userData._origEmissiveIntensity;
      }
    }
  }
}

function selectMeshMeta(meta) {
  if (!meta) return;
  if (meta.kind === 'ceiling' && state.mode === 'dollhouse') return;

  const ent = getEntityInfo(meta.kind, meta.id);
  const availSlots = Object.keys(ent?.slots || {});
  const slot = availSlots.includes(meta.slot) ? meta.slot : (availSlots[0] || '');

  const existingIdx = state.selected.findIndex((s) => s.kind === meta.kind && s.id === meta.id);
  if (state.addMoreMode) {
    if (existingIdx >= 0) {
      state.selected[existingIdx].slot = slot;
      state.selected[existingIdx].whole_object = false;
      state.focusedIndex = existingIdx;
    } else {
      state.selected.push({ kind: meta.kind, id: meta.id, slot, whole_object: false });
      state.focusedIndex = state.selected.length - 1;
    }
    state.addMoreMode = false;
  } else {
    state.selected = [{ kind: meta.kind, id: meta.id, slot, whole_object: false }];
    state.focusedIndex = 0;
  }

  document.getElementById('sent-card').classList.add('hidden');
  renderSelectionPanel();
  refreshHighlights();
}

function renderSelectionPanel() {
  const emptyEl = document.getElementById('empty-selection');
  const activeEl = document.getElementById('active-selection');
  const clearBtn = document.getElementById('btn-clear-all');
  const addMoreBtn = document.getElementById('btn-add-more');
  const multiHint = document.getElementById('multi-hint');

  addMoreBtn.classList.toggle('active', state.addMoreMode);
  multiHint.classList.toggle('hidden', !state.addMoreMode);

  if (!state.selected.length) {
    emptyEl.classList.remove('hidden');
    activeEl.classList.add('hidden');
    clearBtn.classList.add('hidden');
    return;
  }

  emptyEl.classList.add('hidden');
  activeEl.classList.remove('hidden');
  clearBtn.classList.remove('hidden');

  if (state.focusedIndex < 0 || state.focusedIndex >= state.selected.length) {
    state.focusedIndex = state.selected.length - 1;
  }

  // Chips for all selected items
  const chipsEl = document.getElementById('selected-chips');
  chipsEl.innerHTML = '';
  state.selected.forEach((sel, idx) => {
    const ent = getEntityInfo(sel.kind, sel.id);
    const shortName = (ent?.name || sel.id).split('(')[0].trim();
    const chip = document.createElement('div');
    chip.className = 'sel-chip' + (idx === state.focusedIndex ? ' focused' : '');
    chip.innerHTML = `<span>${shortName}</span><button class="chip-x" title="Убрать">×</button>`;
    chip.addEventListener('click', (e) => {
      if (e.target.classList.contains('chip-x')) {
        state.selected.splice(idx, 1);
        state.focusedIndex = Math.min(state.focusedIndex, state.selected.length - 1);
        renderSelectionPanel();
        refreshHighlights();
        return;
      }
      state.focusedIndex = idx;
      renderSelectionPanel();
    });
    chipsEl.appendChild(chip);
  });

  // Focused item details
  const cur = state.selected[state.focusedIndex];
  const ent = getEntityInfo(cur.kind, cur.id);
  document.getElementById('detail-name').textContent = ent?.name || cur.id;

  const dimsEl = document.getElementById('detail-dims');
  if (ent?.dimensions_mm && ent.dimensions_mm.width) {
    const d = ent.dimensions_mm;
    dimsEl.textContent = `Размеры: ${Math.round(d.width / 10)} × ${Math.round(d.depth / 10)} × ${Math.round(d.height / 10)} см`;
  } else {
    dimsEl.textContent = '';
  }

  const slotsMap = ent?.slots || {};
  const curSlotInfo = cur.whole_object ? null : slotsMap[cur.slot];
  const swatch = document.getElementById('detail-swatch');
  const matName = document.getElementById('detail-mat-name');
  if (curSlotInfo) {
    swatch.style.background = curSlotInfo.hex || '#cccccc';
    swatch.classList.remove('hidden');
    matName.textContent = curSlotInfo.material_name || 'Стандартный материал';
  } else {
    swatch.classList.add('hidden');
    matName.textContent = 'Выбран весь предмет целиком';
  }

  // Slot pills
  const pillsEl = document.getElementById('slot-pills');
  pillsEl.innerHTML = '';
  const slotKeys = Object.keys(slotsMap);
  slotKeys.forEach((sk) => {
    const btn = document.createElement('button');
    btn.className = 'choice-pill' + (!cur.whole_object && cur.slot === sk ? ' active' : '');
    btn.textContent = slotsMap[sk].label_ru || sk;
    btn.addEventListener('click', () => {
      cur.slot = sk;
      cur.whole_object = false;
      renderSelectionPanel();
      refreshHighlights();
    });
    pillsEl.appendChild(btn);
  });

  if (cur.kind === 'object' && slotKeys.length > 1) {
    const wholeBtn = document.createElement('button');
    wholeBtn.className = 'choice-pill' + (cur.whole_object ? ' active' : '');
    wholeBtn.textContent = 'Весь предмет';
    wholeBtn.addEventListener('click', () => {
      cur.whole_object = true;
      renderSelectionPanel();
      refreshHighlights();
    });
    pillsEl.appendChild(wholeBtn);
  }
}

// ------------------------- 3D Tape Measure («Линейка») -------------------------
function formatDistanceRu(meters) {
  const cm = Math.round(meters * 100);
  if (cm >= 100) {
    const mStr = (cm / 100).toFixed(2).replace('.', ',');
    return `${cm} см (${mStr} м)`;
  }
  return `${cm} см`;
}

function makeRulerPin(pos) {
  const geo = new THREE.SphereGeometry(0.032, 16, 16);
  const mat = new THREE.MeshBasicMaterial({ color: 0xf59e0b });
  const m = new THREE.Mesh(geo, mat);
  m.position.copy(pos);
  rulerGroup.add(m);
  return m;
}

function makeRulerLine(a, b) {
  const geo = new THREE.BufferGeometry().setFromPoints([a, b]);
  const mat = new THREE.LineBasicMaterial({ color: 0xf59e0b, linewidth: 2 });
  const line = new THREE.Line(geo, mat);
  rulerGroup.add(line);
  return line;
}

function cancelLiveRuler() {
  state.rulerStart = null;
  if (state.rulerLiveLine) {
    rulerGroup.remove(state.rulerLiveLine);
    state.rulerLiveLine.geometry.dispose();
    state.rulerLiveLine = null;
  }
  if (state.rulerLiveLabel) {
    state.rulerLiveLabel.remove();
    state.rulerLiveLabel = null;
  }
}

function clearAllRulers() {
  cancelLiveRuler();
  for (const r of state.rulerMeasurements) {
    rulerGroup.remove(r.line);
    rulerGroup.remove(r.pinA);
    rulerGroup.remove(r.pinB);
    r.labelEl.remove();
  }
  state.rulerMeasurements = [];
  document.getElementById('ruler-status').textContent =
    '📏 Кликните на первую точку (например, край дивана), затем на вторую (край стойки)';
}

function handleRulerClick(hitPoint) {
  if (!state.rulerStart) {
    state.rulerStart = { point: hitPoint.clone(), pin: makeRulerPin(hitPoint) };
    state.rulerLiveLine = makeRulerLine(hitPoint, hitPoint.clone());
    const el = document.createElement('div');
    el.className = 'ruler-pill';
    el.textContent = '0 см';
    document.getElementById('ruler-labels').appendChild(el);
    state.rulerLiveLabel = el;
    document.getElementById('ruler-status').textContent = '📏 Теперь кликните на вторую точку — увидите точное расстояние';
  } else {
    const a = state.rulerStart.point.clone();
    const b = hitPoint.clone();
    const pinA = state.rulerStart.pin;
    const pinB = makeRulerPin(b);
    const line = makeRulerLine(a, b);
    const labelEl = document.createElement('div');
    labelEl.className = 'ruler-pill';
    labelEl.textContent = formatDistanceRu(a.distanceTo(b));
    document.getElementById('ruler-labels').appendChild(labelEl);
    state.rulerMeasurements.push({ a, b, line, pinA, pinB, labelEl });

    // Remove temporary live helpers (keep pinA owned by committed measurement)
    state.rulerStart = null;
    if (state.rulerLiveLine) {
      rulerGroup.remove(state.rulerLiveLine);
      state.rulerLiveLine.geometry.dispose();
      state.rulerLiveLine = null;
    }
    if (state.rulerLiveLabel) {
      state.rulerLiveLabel.remove();
      state.rulerLiveLabel = null;
    }
    document.getElementById('ruler-status').textContent =
      `📏 Измерено: ${labelEl.textContent}. Можете измерить ещё один проход или очистить.`;
  }
}

function updateRulerLabels() {
  const project = (pt, el) => {
    const v = pt.clone().project(camera);
    if (v.z > 1.0) {
      el.style.display = 'none';
      return;
    }
    el.style.display = 'block';
    el.style.left = `${(v.x * 0.5 + 0.5) * window.innerWidth}px`;
    el.style.top = `${(-v.y * 0.5 + 0.5) * window.innerHeight}px`;
  };
  for (const r of state.rulerMeasurements) {
    const mid = r.a.clone().add(r.b).multiplyScalar(0.5);
    project(mid, r.labelEl);
  }
  if (state.rulerStart && state.rulerLiveLine && state.rulerLiveLabel) {
    const posAttr = state.rulerLiveLine.geometry.attributes.position;
    const b = new THREE.Vector3(posAttr.getX(1), posAttr.getY(1), posAttr.getZ(1));
    const mid = state.rulerStart.point.clone().add(b).multiplyScalar(0.5);
    project(mid, state.rulerLiveLabel);
  }
}

// ------------------------- Pointer Interactions -------------------------
let dragging = false;
let dragMoved = 0;
let lastX = 0, lastY = 0;
let lastClickTime = 0;

function raycastFromEvent(e) {
  const rect = canvas.getBoundingClientRect();
  pointerNDC.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
  pointerNDC.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
  raycaster.setFromCamera(pointerNDC, camera);
  const targets = state.allMeshes.filter((m) => m.visible);
  return raycaster.intersectObjects(targets, false);
}

canvas.addEventListener('pointerdown', (e) => {
  if (e.button !== 0) return;
  dragging = true;
  dragMoved = 0;
  lastX = e.clientX;
  lastY = e.clientY;
  state.anim = null;
});

window.addEventListener('pointermove', (e) => {
  if (dragging) {
    const dx = e.clientX - lastX;
    const dy = e.clientY - lastY;
    dragMoved += Math.hypot(dx, dy);
    lastX = e.clientX;
    lastY = e.clientY;

    if (state.mode === 'dollhouse') {
      state.orbitYaw -= dx * 0.006;
      state.orbitPitch = Math.max(0.22, Math.min(1.45, state.orbitPitch + dy * 0.006));
    } else {
      state.yaw += dx * 0.0042;
      state.pitch = Math.max(-0.88, Math.min(0.82, state.pitch + dy * 0.0038));
    }
    state.activeCamId = null;
    updateCameraBarActive();
    applyCameraRig();
    return;
  }

  // Hover feedback only when pointer is over the canvas
  if (e.target !== canvas) {
    document.getElementById('hover-tag').classList.add('hidden');
    walkRing.visible = false;
    return;
  }

  const hits = raycastFromEvent(e);
  const hoverEl = document.getElementById('hover-tag');

  if (!hits.length) {
    hoverEl.classList.add('hidden');
    walkRing.visible = false;
    if (hoveredMeshKey) { hoveredMeshKey = ''; refreshHighlights(); }
    return;
  }

  const hit = hits[0];
  const meta = getMeshMeta(hit.object);

  if (state.mode === 'ruler') {
    walkRing.visible = false;
    hoverEl.classList.add('hidden');
    if (state.rulerStart && state.rulerLiveLine && state.rulerLiveLabel) {
      const posAttr = state.rulerLiveLine.geometry.attributes.position;
      posAttr.setXYZ(1, hit.point.x, hit.point.y, hit.point.z);
      posAttr.needsUpdate = true;
      state.rulerLiveLabel.textContent = formatDistanceRu(state.rulerStart.point.distanceTo(hit.point));
    }
    return;
  }

  if (state.mode === 'walk') {
    if (meta && meta.kind === 'floor') {
      walkRing.position.set(hit.point.x, hit.point.y + 0.012, hit.point.z);
      walkRing.visible = true;
      hoverEl.textContent = '🚶 Нажмите, чтобы перейти сюда';
      hoverEl.style.left = `${e.clientX}px`;
      hoverEl.style.top = `${e.clientY}px`;
      hoverEl.classList.remove('hidden');
    } else {
      walkRing.visible = false;
      hoverEl.classList.add('hidden');
    }
    if (hoveredMeshKey) { hoveredMeshKey = ''; refreshHighlights(); }
    return;
  }

  // Select / Dollhouse hover
  walkRing.visible = false;
  if (meta) {
    const key = `${meta.kind}:${meta.id}:${meta.slot}`;
    if (hoveredMeshKey !== key) {
      hoveredMeshKey = key;
      refreshHighlights();
    }
    hoverEl.textContent = friendlyHoverText(meta);
    hoverEl.style.left = `${e.clientX}px`;
    hoverEl.style.top = `${e.clientY}px`;
    hoverEl.classList.remove('hidden');
  } else {
    hoverEl.classList.add('hidden');
  }
});

window.addEventListener('pointerup', (e) => {
  if (!dragging) return;
  dragging = false;
  if (dragMoved > 6 || e.target !== canvas) return;

  const hits = raycastFromEvent(e);
  if (!hits.length) return;
  const hit = hits[0];
  const meta = getMeshMeta(hit.object);

  if (state.mode === 'ruler') {
    handleRulerClick(hit.point);
    return;
  }

  if (state.mode === 'walk') {
    if (meta && meta.kind === 'floor') {
      const dest = clampInsideRoom(new THREE.Vector3(hit.point.x, state.eyeHeight, hit.point.z));
      const lookDir = getCameraLookTarget().sub(state.camPos).normalize();
      const nextLook = dest.clone().addScaledVector(lookDir, 2.5);
      startTransition(dest, nextLook, camera.fov, 480);
    }
    return;
  }

  // Double-click on floor in Select mode smoothly walks there too!
  const now = performance.now();
  const isDblClick = (now - lastClickTime) < 340;
  lastClickTime = now;
  if (isDblClick && state.mode === 'select' && meta && meta.kind === 'floor') {
    const dest = clampInsideRoom(new THREE.Vector3(hit.point.x, state.eyeHeight, hit.point.z));
    const lookDir = getCameraLookTarget().sub(state.camPos).normalize();
    startTransition(dest, dest.clone().addScaledVector(lookDir, 2.5), camera.fov, 480);
    return;
  }

  if (meta) selectMeshMeta(meta);
});

canvas.addEventListener('wheel', (e) => {
  e.preventDefault();
  state.anim = null;
  // Normalize delta across mouse wheel notches, precision touchpads, and line-mode scrolling
  let normY = e.deltaY;
  if (e.deltaMode === 1) normY *= 24;
  else if (e.deltaMode === 2) normY *= 200;
  normY = Math.max(-120, Math.min(120, normY));

  if (state.mode === 'dollhouse') {
    const zoomStep = normY * 0.0045;
    state.targetOrbitDist = Math.max(3.0, Math.min(22.0, state.targetOrbitDist + zoomStep));
  } else {
    // Calm, smooth proportional step (~14 cm per mouse-wheel notch, ~1-3 cm on trackpad)
    const dir = new THREE.Vector3(0, 0, -1).applyEuler(new THREE.Euler(0, state.yaw, 0, 'YXZ'));
    const step = -normY * 0.0014;
    const candidate = state.targetCamPos.clone().addScaledVector(dir, step);
    candidate.y = state.eyeHeight;
    const safeNext = clampInsideRoom(candidate, state.targetCamPos);
    safeNext.y = state.eyeHeight;
    state.targetCamPos.copy(safeNext);
  }
}, { passive: false });

// ------------------------- GLB Loading & Live Auto-Sync -------------------------
async function loadRoomGLB(glbUrl, preserveCamera = false) {
  const gltf = await gltfLoader.loadAsync(glbUrl);
  if (state.roomRoot) {
    scene.remove(state.roomRoot);
  }
  state.roomRoot = gltf.scene;
  state.allMeshes = [];
  state.ceilingMeshes = [];
  state.floorMeshes = [];

  // Clone per-mesh materials + enable crisp real-time PBR shadows & studio environment reflections!
  gltf.scene.traverse((child) => {
    if (child.isMesh) {
      if (child.material) {
        child.material = child.material.clone();
        if ('envMapIntensity' in child.material) child.material.envMapIntensity = 0.95;
      }
      const meta = getMeshMeta(child);
      const isTransparent = Boolean(child.material && child.material.transparent && child.material.opacity < 0.6);
      if (meta?.kind === 'ceiling') {
        state.ceilingMeshes.push(child);
        child.castShadow = false;
        child.receiveShadow = true;
      } else if (meta?.kind === 'floor') {
        state.floorMeshes.push(child);
        child.castShadow = false;
        child.receiveShadow = true;
      } else {
        child.castShadow = !isTransparent;
        child.receiveShadow = true;
      }
      state.allMeshes.push(child);
    }
  });

  // Compute room bounding box center & size for Dollhouse orbit + balanced interior lighting + shadow frustum
  const box = new THREE.Box3().setFromObject(gltf.scene);
  const bSize = new THREE.Vector3();
  box.getCenter(state.roomCenter);
  box.getSize(bSize);
  state.roomCenter.y = Math.min(state.roomCenter.y, 1.2);
  const maxSpan = Math.max(bSize.x, bSize.z, 5.0);
  state.defaultOrbitDist = Math.max(8.4, maxSpan * 1.28);
  const lightY = Math.max(2.4, bSize.y - 0.55);
  fillKitchen.position.set(state.roomCenter.x - bSize.x * 0.22, lightY, state.roomCenter.z + bSize.z * 0.20);
  fillCorridor.position.set(state.roomCenter.x + bSize.x * 0.22, lightY, state.roomCenter.z - bSize.z * 0.20);
  // Fit directional shadow frustum cleanly around the room
  const pad = maxSpan * 0.65;
  sunDir.target.position.copy(state.roomCenter);
  sunDir.position.set(state.roomCenter.x - maxSpan * 0.72, bSize.y + 4.2, state.roomCenter.z + maxSpan * 0.28);
  sunDir.shadow.camera.left = -pad;
  sunDir.shadow.camera.right = pad;
  sunDir.shadow.camera.top = pad;
  sunDir.shadow.camera.bottom = -pad;
  sunDir.shadow.camera.updateProjectionMatrix();

  scene.add(gltf.scene);

  // Respect current dollhouse ceiling state
  const hideCeil = (state.mode === 'dollhouse');
  state.ceilingMeshes.forEach((m) => { m.visible = !hideCeil; });
  refreshHighlights();

  if (!preserveCamera) {
    const startCam = state.api.cameras.find((c) => c.id === 'entry') || state.api.cameras[0];
    jumpToPresetCamera(startCam, false);
  }
}

function updateCameraBar() {
  const bar = document.getElementById('camera-bar');
  bar.innerHTML = '';
  for (const c of state.api.cameras) {
    const btn = document.createElement('button');
    btn.className = 'cam-chip' + (c.custom ? ' custom' : '') + (c.id === state.activeCamId ? ' active' : '');
    btn.textContent = c.custom ? `★ ${c.label_ru}` : c.label_ru;
    btn.addEventListener('click', () => jumpToPresetCamera(c, true));
    bar.appendChild(btn);
  }
}

function updateCameraBarActive() {
  const bar = document.getElementById('camera-bar');
  [...bar.children].forEach((btn, idx) => {
    const c = state.api?.cameras?.[idx];
    btn.classList.toggle('active', Boolean(c && c.id === state.activeCamId));
  });
}

function showToast(msg, durationMs = 3400) {
  const t = document.getElementById('toast');
  t.textContent = msg;
  t.classList.remove('hidden');
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => t.classList.add('hidden'), durationMs);
}

async function fetchStateAndInit(initial = false) {
  const resp = await fetch('/api/state', { cache: 'no-store' });
  const data = await resp.json();
  if (!data.ok) throw new Error(data.message || 'Ошибка загрузки состояния');

  const projectSwitched = state.projectId && (state.projectId !== data.project_id || state.roomId !== data.room_id);
  const changed = projectSwitched || (state.sceneHash && state.sceneHash !== data.scene_hash);
  state.api = data;
  state.projectId = data.project_id;
  state.roomId = data.room_id;
  state.sceneHash = data.scene_hash;

  const draftTag = data.is_draft ? ' (черновик)' : '';
  document.getElementById('room-subtitle').textContent =
    `${data.room_name_ru} · версия ${data.revision}${draftTag}`;
  updateCameraBar();

  if (initial) {
    await loadRoomGLB(data.glb_url, false);
    document.getElementById('loading-overlay').classList.add('hidden');
  } else if (changed) {
    if (projectSwitched) {
      state.selected = [];
      state.focusedIndex = -1;
      clearAllRulers();
    }
    showToast(projectSwitched ? `Переключаемся на «${data.room_name_ru}»…` : `Обновляем комнату (версия ${data.revision})…`, 2500);
    await loadRoomGLB(data.glb_url, !projectSwitched);
    renderSelectionPanel();
    showToast(projectSwitched ? `Открыт проект «${data.room_name_ru}»!` : `Сцена обновилась до версии ${data.revision}!`, 3500);
  }
}

// ------------------------- Agent Bridge: "Передать агенту" & "Сохранить ракурс" -------------------------
function getCurrentCameraPayload() {
  const posMm = threeToMm(camera.position);
  const tgtMm = threeToMm(getCameraLookTarget());
  const hFov = Math.max(40, Math.min(92, vFovToHFov(camera.fov, camera.aspect)));
  return {
    position_mm: posMm,
    target_mm: tgtMm,
    fov_deg: Math.round(hFov * 10) / 10,
  };
}

document.getElementById('btn-send-agent').addEventListener('click', async () => {
  const btn = document.getElementById('btn-send-agent');
  btn.disabled = true;
  try {
    // Render crisp current frame before snapshot
    renderer.render(scene, camera);
    const shotDataUrl = canvas.toDataURL('image/png');
    const note = document.getElementById('note-input').value.trim();

    const resp = await fetch('/api/selection', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        items: state.selected,
        action_hint: state.actionHint,
        note,
        camera: getCurrentCameraPayload(),
        screenshot_data_url: shotDataUrl,
      }),
    });
    const res = await resp.json();
    if (!res.ok) throw new Error(res.message || 'Не удалось сохранить выбор');

    document.getElementById('sent-summary').textContent = res.summary_ru;
    document.getElementById('sent-phrase').textContent = `«${res.chat_prompt_ru}»`;
    document.getElementById('sent-card').classList.remove('hidden');
    document.getElementById('btn-copy-phrase').dataset.phrase = res.chat_prompt_ru;
    showToast('✅ Передано агенту! Напишите ему в чат.');
  } catch (err) {
    showToast('Ошибка отправки: ' + err.message, 4500);
  } finally {
    btn.disabled = false;
  }
});

document.getElementById('btn-copy-phrase').addEventListener('click', async (e) => {
  const phrase = e.currentTarget.dataset.phrase || 'Посмотри, что я выбрала в 3D';
  try {
    await navigator.clipboard.writeText(phrase);
    showToast('📋 Фраза скопирована! Вставьте её в чат.');
  } catch {
    showToast(`Скажите агенту: «${phrase}»`);
  }
});

// Bookmark camera popover
const bmPop = document.getElementById('bookmark-popover');
document.getElementById('btn-bookmark-cam').addEventListener('click', () => {
  bmPop.classList.toggle('hidden');
  if (!bmPop.classList.contains('hidden')) {
    document.getElementById('bookmark-name').value = '';
    document.getElementById('bookmark-name').focus();
  }
});
document.getElementById('btn-bookmark-cancel').addEventListener('click', () => bmPop.classList.add('hidden'));
document.getElementById('btn-bookmark-save').addEventListener('click', async () => {
  const label = document.getElementById('bookmark-name').value.trim();
  const camPayload = getCurrentCameraPayload();
  const resp = await fetch('/api/save-camera', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...camPayload, label_ru: label }),
  });
  const res = await resp.json();
  if (res.ok) {
    bmPop.classList.add('hidden');
    await fetchStateAndInit(false);
    state.activeCamId = res.camera.id;
    updateCameraBarActive();
    showToast(`📷 Ракурс «${res.camera.name}» сохранён! Агент сможет сделать с него фото.`, 4500);
  }
});

// UI controls wiring
document.querySelectorAll('.mode-btn').forEach((btn) => {
  btn.addEventListener('click', () => setMode(btn.dataset.mode, true));
});
document.getElementById('btn-reset-view').addEventListener('click', () => {
  setMode('select', false);
  const entry = state.api?.cameras?.find((c) => c.id === 'entry') || state.api?.cameras?.[0];
  if (entry) jumpToPresetCamera(entry, true);
  showToast('Вид сброшен на «От входа»', 2000);
});
document.getElementById('btn-help').addEventListener('click', () => {
  document.getElementById('help-modal').classList.remove('hidden');
});
document.getElementById('btn-help-close').addEventListener('click', () => {
  document.getElementById('help-modal').classList.add('hidden');
});
document.getElementById('btn-ruler-clear').addEventListener('click', clearAllRulers);

document.getElementById('btn-clear-all').addEventListener('click', () => {
  state.selected = [];
  state.focusedIndex = -1;
  state.addMoreMode = false;
  renderSelectionPanel();
  refreshHighlights();
});

document.getElementById('btn-add-more').addEventListener('click', () => {
  state.addMoreMode = !state.addMoreMode;
  renderSelectionPanel();
});

document.querySelectorAll('#action-pills .choice-pill').forEach((btn) => {
  btn.addEventListener('click', () => {
    const val = btn.dataset.action;
    state.actionHint = (state.actionHint === val) ? '' : val;
    document.querySelectorAll('#action-pills .choice-pill').forEach((b) => {
      b.classList.toggle('active', b.dataset.action === state.actionHint);
    });
  });
});

// ------------------------- Render Loop & Resize -------------------------
window.addEventListener('resize', () => {
  const prevHFov = vFovToHFov(camera.fov, camera.aspect);
  camera.aspect = window.innerWidth / window.innerHeight;
  camera.fov = hFovToVFov(prevHFov, camera.aspect);
  camera.updateProjectionMatrix();
  renderer.setSize(window.innerWidth, window.innerHeight);
});

function animate(now) {
  requestAnimationFrame(animate);
  const dt = state.lastFrameTime ? Math.min(0.05, (now - state.lastFrameTime) / 1000) : 0.016;
  state.lastFrameTime = now;

  if (state.anim) {
    const a = state.anim;
    let t = Math.min(1, (now - a.t0) / a.dur);
    // Smooth cubic ease-in-out
    const e = t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
    const pos = a.fromPos.clone().lerp(a.toPos, e);
    const look = a.fromLook.clone().lerp(a.toLook, e);
    camera.fov = a.fromFov + (a.toFov - a.fromFov) * e;
    camera.updateProjectionMatrix();
    syncRigFromPositionAndLook(pos, look);
    applyCameraRig();
    if (t >= 1) state.anim = null;
  } else {
    const alpha = 1 - Math.exp(-11 * dt);
    if (state.mode === 'dollhouse') {
      if (Math.abs(state.orbitDist - state.targetOrbitDist) > 0.001) {
        state.orbitDist += (state.targetOrbitDist - state.orbitDist) * alpha;
        applyCameraRig();
      }
    } else if (state.camPos.distanceToSquared(state.targetCamPos) > 0.00001) {
      state.camPos.lerp(state.targetCamPos, alpha);
      applyCameraRig();
    }
  }
  updateRulerLabels();
  renderer.render(scene, camera);
}

// Start!
fetchStateAndInit(true).catch((err) => {
  document.querySelector('.loading-title').textContent = 'Не удалось загрузить 3D-комнату';
  document.querySelector('.loading-sub').textContent = err.message;
});
setInterval(() => {
  if (!document.hidden && state.api) {
    fetchStateAndInit(false).catch(() => {});
  }
}, 3000);
requestAnimationFrame(animate);
