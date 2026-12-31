import { useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { CSS2DObject, CSS2DRenderer } from "three/addons/renderers/CSS2DRenderer.js";
import { Brain, Compass, FileCode2, GitBranch, RotateCcw } from "lucide-react";
import { type Locale, translate, useI18n } from "../i18n";
import type { ObservedSessionSummary } from "../types";
import {
  ActivityPhaseBadge,
  activityPhaseBadgeHtml,
  collectSubtreeDescendants,
  getMissionChip,
  getWorkHeadline,
  hasActiveInSubtree,
  resolveActivityPhase,
} from "./ActivityPhaseBadge";
import { agentBadgeSvgHtml, AgentIcon } from "./AgentIcon";

interface Props {
  roots: ObservedSessionSummary[];
  selectedId: string | null;
  onSelect: (sessionId: string) => void;
  heightClass?: string;
}

interface NodeRecord {
  session: ObservedSessionSummary;
  familyRootId: string;
  parentSession?: ObservedSessionSummary;
  position: THREE.Vector3;
  parentPosition?: THREE.Vector3;
  isActive: boolean;
  isSelected: boolean;
  isSubagent: boolean;
  radius: number;
  colorHex: number;
}

interface FamilyDisc {
  familyRootId: string;
  center: THREE.Vector3;
  radius: number;
  colorHex: number;
}

interface AnimatedOrb {
  mesh: THREE.Mesh;
  mat: THREE.MeshStandardMaterial;
  halo?: THREE.Mesh;
  reticle?: THREE.Mesh;
  label?: CSS2DObject;
  baseY: number;
  phase: number;
  isActive: boolean;
  isSelected: boolean;
  sessionId: string;
  familyRootId: string;
  baseEmissive: number;
}

interface EdgeVisual {
  mesh: THREE.Mesh | THREE.Line;
  mat: THREE.MeshBasicMaterial | THREE.LineBasicMaterial;
  familyRootId: string;
  isParentChild: boolean;
  baseOpacity: number;
}

interface AnimatedPulse {
  mesh: THREE.Mesh;
  curve: THREE.QuadraticBezierCurve3;
  speed: number;
  offset: number;
  familyRootId: string;
}

const COLOR_AGY = 0x22d3ee; // Antigravity Cyan
const COLOR_CODEX = 0xf59e0b; // Codex Amber
const COLOR_SUBAGENT = 0xd946ef; // Subagent Fuchsia
const COLOR_ERROR = 0xfb7185; // Error Rose
const HUB_POS = new THREE.Vector3(0, 4.3, 0);

function pickNodeColor(session: ObservedSessionSummary): number {
  if (session.status === "error") return COLOR_ERROR;
  if (session.is_subagent) return COLOR_SUBAGENT;
  if (session.source === "codex") return COLOR_CODEX;
  return COLOR_AGY;
}

function shortWorkLabel(session: ObservedSessionSummary, locale: Locale): string {
  const headline = getWorkHeadline(session, locale);
  const raw =
    session.is_subagent && session.role && !headline.includes(session.role)
      ? `${session.role}: ${headline}`
      : headline;
  return raw.length > 24 ? raw.slice(0, 23) + "…" : raw;
}

function subtreeHasId(session: ObservedSessionSummary, targetId: string | null): boolean {
  if (!targetId) return false;
  if (session.session_id === targetId) return true;
  return session.children.some((child) => subtreeHasId(child, targetId));
}

function computeHierarchicalLayout(
  roots: ObservedSessionSummary[],
  selectedId: string | null,
): { records: NodeRecord[]; discs: FamilyDisc[] } {
  const scored = [...roots].sort((a, b) => {
    const aSel = subtreeHasId(a, selectedId) ? 1 : 0;
    const bSel = subtreeHasId(b, selectedId) ? 1 : 0;
    if (aSel !== bSel) return bSel - aSel;
    const aAct = hasActiveInSubtree(a) ? 1 : 0;
    const bAct = hasActiveInSubtree(b) ? 1 : 0;
    if (aAct !== bAct) return bAct - aAct;
    const aSub = a.children.length > 0 ? 1 : 0;
    const bSub = b.children.length > 0 ? 1 : 0;
    if (aSub !== bSub) return bSub - aSub;
    return a.seconds_since_activity - b.seconds_since_activity;
  });

  const visibleRoots = scored.slice(0, 12);
  const agyRoots = visibleRoots.filter((r) => r.source !== "codex");
  const codexRoots = visibleRoots.filter((r) => r.source === "codex");

  const records: NodeRecord[] = [];
  const discs: FamilyDisc[] = [];

  const placeHemisphere = (
    list: ObservedSessionSummary[],
    startAngle: number,
    endAngle: number,
    ringRadius: number,
  ) => {
    const n = list.length;
    if (n === 0) return;

    list.forEach((root, idx) => {
      const t = n === 1 ? 0.5 : idx / (n - 1);
      const angle = startAngle + t * (endAngle - startAngle);
      const descendants = collectSubtreeDescendants(root).slice(0, 8);
      const hasChildren = descendants.length > 0;
      const isRootActive = hasActiveInSubtree(root);
      const r = isRootActive ? ringRadius * 0.78 : ringRadius;
      const rx = Math.cos(angle) * r;
      const rz = Math.sin(angle) * r;
      const ry = isRootActive ? 1.15 : 0.65;
      const rootPos = new THREE.Vector3(rx, ry, rz);

      records.push({
        session: root,
        familyRootId: root.session_id,
        position: rootPos,
        parentPosition: HUB_POS,
        isActive: root.status === "active",
        isSelected: root.session_id === selectedId,
        isSubagent: false,
        radius: isRootActive ? 0.5 : 0.36,
        colorHex: pickNodeColor(root),
      });

      if (hasChildren) {
        const childY = -2.35;
        const coneRadius =
          descendants.length === 1 ? 0 : Math.min(2.1, 1.15 + descendants.length * 0.16);

        discs.push({
          familyRootId: root.session_id,
          center: new THREE.Vector3(rx, childY - 0.35, rz),
          radius: Math.max(1.05, coneRadius + 0.65),
          colorHex: pickNodeColor(root),
        });

        descendants.forEach(({ session: child, depth }, cIdx) => {
          const cAngle = angle + (cIdx / Math.max(1, descendants.length)) * Math.PI * 2;
          const cx = rx + Math.cos(cAngle) * coneRadius;
          const cz = rz + Math.sin(cAngle) * coneRadius;
          const cy = depth > 1 ? childY - 0.55 : childY;
          const cPos = new THREE.Vector3(cx, cy, cz);

          records.push({
            session: child,
            familyRootId: root.session_id,
            parentSession: root,
            position: cPos,
            parentPosition: rootPos,
            isActive: child.status === "active",
            isSelected: child.session_id === selectedId,
            isSubagent: true,
            radius: child.status === "active" ? 0.32 : 0.24,
            colorHex: pickNodeColor(child),
          });
        });
      }
    });
  };

  if (agyRoots.length > 0 && codexRoots.length > 0) {
    placeHemisphere(agyRoots, Math.PI * 0.14, Math.PI * 0.92, 6.8);
    placeHemisphere(codexRoots, Math.PI * 1.14, Math.PI * 1.92, 6.8);
  } else {
    placeHemisphere(visibleRoots, 0, Math.PI * 1.85, 6.4);
  }

  return { records, discs };
}

function createLabelElement(rec: NodeRecord, locale: Locale): HTMLDivElement {
  const wrap = document.createElement("div");
  wrap.className = "pointer-events-none select-none";

  const pill = document.createElement("div");
  const isCodex = rec.session.source === "codex";
  const accentBorder = rec.isSelected
    ? "border-white/90 bg-slate-950/95 shadow-[0_0_18px_rgba(34,211,238,0.5)]"
    : rec.isSubagent
      ? "border-fuchsia-400/65 bg-slate-950/92"
      : isCodex
        ? "border-amber-400/65 bg-slate-950/92"
        : "border-cyan-400/65 bg-slate-950/92";

  pill.className = `flex items-center gap-1.5 whitespace-nowrap rounded-lg border px-2 py-0.5 text-[10px] text-slate-100 backdrop-blur-sm ${accentBorder}`;

  const iconWrap = document.createElement("span");
  iconWrap.className = "inline-flex shrink-0 items-center";
  iconWrap.innerHTML = agentBadgeSvgHtml({
    source: rec.session.source,
    isSubagent: rec.isSubagent,
    agentType: rec.session.agent_type,
    role: rec.session.role,
  });

  const phaseWrap = document.createElement("span");
  phaseWrap.className = "inline-flex shrink-0 items-center";
  phaseWrap.innerHTML = activityPhaseBadgeHtml(resolveActivityPhase(rec.session), locale);

  const title = document.createElement("span");
  title.className = "font-semibold";
  title.textContent = shortWorkLabel(rec.session, locale);

  pill.appendChild(iconWrap);
  pill.appendChild(phaseWrap);
  pill.appendChild(title);

  const descendantCount = collectSubtreeDescendants(rec.session).length;
  if (!rec.isSubagent && descendantCount > 0) {
    const subTag = document.createElement("span");
    subTag.className =
      "rounded bg-fuchsia-500/25 px-1 py-0.5 font-mono text-[8.5px] font-bold tabular-nums text-fuchsia-200";
    subTag.textContent = translate(locale, "topo.subCountShort", { count: descendantCount });
    pill.appendChild(subTag);
  } else if (rec.session.steps_total > 0) {
    const prog = document.createElement("span");
    prog.className = "font-mono text-[9px] tabular-nums text-emerald-300";
    prog.textContent = `${rec.session.steps_done}/${rec.session.steps_total}`;
    pill.appendChild(prog);
  }

  wrap.appendChild(pill);
  return wrap;
}

function disposeGroup(group: THREE.Group) {
  group.traverse((obj) => {
    const maybeLabel = obj as unknown as { element?: HTMLElement };
    if (maybeLabel.element && maybeLabel.element.parentNode) {
      maybeLabel.element.parentNode.removeChild(maybeLabel.element);
    }
    if (obj instanceof THREE.Mesh || obj instanceof THREE.Line || obj instanceof THREE.Points) {
      obj.geometry.dispose();
      if (Array.isArray(obj.material)) {
        obj.material.forEach((m) => m.dispose());
      } else {
        obj.material.dispose();
      }
    }
  });
  group.clear();
}

export function AgentTopology3D({
  roots,
  selectedId,
  onSelect,
  heightClass = "h-[400px] sm:h-[460px]",
}: Props) {
  const { locale, t } = useI18n();
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [hoveredRec, setHoveredRec] = useState<NodeRecord | null>(null);
  const [prefersReducedMotion, setPrefersReducedMotion] = useState(() =>
    typeof window !== "undefined" && typeof window.matchMedia === "function"
      ? window.matchMedia("(prefers-reduced-motion: reduce)").matches
      : false,
  );
  const [autoOrbit, setAutoOrbit] = useState(false);
  const [webglError, setWebglError] = useState<string | null>(null);

  const onSelectRef = useRef(onSelect);
  onSelectRef.current = onSelect;
  const autoOrbitRef = useRef(autoOrbit);
  autoOrbitRef.current = prefersReducedMotion ? false : autoOrbit;
  const reducedMotionRef = useRef(prefersReducedMotion);
  reducedMotionRef.current = prefersReducedMotion;

  const graphGroupRef = useRef<THREE.Group | null>(null);
  const pickMeshesRef = useRef<THREE.Mesh[]>([]);
  const orbsRef = useRef<AnimatedOrb[]>([]);
  const edgesRef = useRef<EdgeVisual[]>([]);
  const pulsesRef = useRef<AnimatedPulse[]>([]);
  const recByIdRef = useRef<Map<string, NodeRecord>>(new Map());
  const hoveredIdRef = useRef<string | null>(null);
  const selectedFamilyRef = useRef<string | null>(null);
  const targetLookAtRef = useRef<THREE.Vector3>(new THREE.Vector3(0, 0.3, 0));
  const controlsRef = useRef<OrbitControls | null>(null);
  const cameraRef = useRef<THREE.PerspectiveCamera | null>(null);

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const onChange = (ev: MediaQueryListEvent) => {
      setPrefersReducedMotion(ev.matches);
      if (ev.matches) setAutoOrbit(false);
    };
    setPrefersReducedMotion(mq.matches);
    if (mq.matches) setAutoOrbit(false);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  const { records, discs } = useMemo(
    () => computeHierarchicalLayout(roots, selectedId),
    [roots, selectedId],
  );

  const selectedRec = useMemo(
    () => records.find((r) => r.session.session_id === selectedId) ?? null,
    [records, selectedId],
  );
  selectedFamilyRef.current = selectedRec?.familyRootId ?? null;

  const resetCamera = () => {
    targetLookAtRef.current.set(0, 0.3, 0);
    if (cameraRef.current && controlsRef.current) {
      cameraRef.current.position.set(0, 6.8, 16.5);
      controlsRef.current.target.set(0, 0.3, 0);
      controlsRef.current.update();
    }
  };

  // Mount Three.js scene once.
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({
        antialias: true,
        alpha: true,
        powerPreference: "high-performance",
      });
    } catch (err) {
      setWebglError(err instanceof Error ? err.message : "WebGL unavailable");
      return;
    }

    const width = Math.max(container.clientWidth, 320);
    const height = Math.max(container.clientHeight, 320);

    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(width, height);
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.15;
    renderer.domElement.style.display = "block";
    renderer.domElement.style.width = "100%";
    renderer.domElement.style.height = "100%";
    container.appendChild(renderer.domElement);

    const labelRenderer = new CSS2DRenderer();
    labelRenderer.setSize(width, height);
    labelRenderer.domElement.style.position = "absolute";
    labelRenderer.domElement.style.top = "0";
    labelRenderer.domElement.style.left = "0";
    labelRenderer.domElement.style.pointerEvents = "none";
    container.appendChild(labelRenderer.domElement);

    const scene = new THREE.Scene();
    scene.fog = new THREE.FogExp2(0x020617, 0.018);

    const camera = new THREE.PerspectiveCamera(46, width / height, 0.1, 140);
    camera.position.set(0, 6.8, 16.5);
    cameraRef.current = camera;

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.07;
    controls.minDistance = 5;
    controls.maxDistance = 32;
    controls.maxPolarAngle = Math.PI * 0.85;
    controls.target.set(0, 0.3, 0);
    controls.autoRotate = autoOrbitRef.current;
    controls.autoRotateSpeed = 0.38;
    controlsRef.current = controls;

    // Lights
    const ambient = new THREE.AmbientLight(0x94a3b8, 1.0);
    const keyLight = new THREE.DirectionalLight(0xe0f2fe, 2.2);
    keyLight.position.set(8, 14, 10);
    const rimLight = new THREE.PointLight(0xd946ef, 18, 40);
    rimLight.position.set(-10, -1, -8);
    const warmFill = new THREE.PointLight(0xf59e0b, 14, 36);
    warmFill.position.set(10, 2, -6);
    scene.add(ambient, keyLight, rimLight, warmFill);

    // Static tier backdrop
    const backdropGroup = new THREE.Group();
    scene.add(backdropGroup);

    const makeTierRing = (radius: number, y: number, color: number, opacity: number) => {
      const geo = new THREE.RingGeometry(radius - 0.025, radius + 0.025, 96);
      geo.rotateX(-Math.PI / 2);
      const mat = new THREE.MeshBasicMaterial({
        color,
        transparent: true,
        opacity,
        side: THREE.DoubleSide,
      });
      const ring = new THREE.Mesh(geo, mat);
      ring.position.y = y;
      return ring;
    };
    backdropGroup.add(makeTierRing(6.8, 0.65, 0x38bdf8, 0.16));
    backdropGroup.add(makeTierRing(7.6, -2.7, 0xd946ef, 0.12));

    // Top-Tier ATG HUB
    const hubOuter = new THREE.Mesh(
      new THREE.IcosahedronGeometry(0.75, 1),
      new THREE.MeshStandardMaterial({
        color: 0x22d3ee,
        emissive: 0x0891b2,
        emissiveIntensity: 0.6,
        wireframe: true,
        transparent: true,
        opacity: 0.7,
      }),
    );
    hubOuter.position.copy(HUB_POS);
    const hubInner = new THREE.Mesh(
      new THREE.SphereGeometry(0.38, 20, 20),
      new THREE.MeshStandardMaterial({
        color: 0x34d399,
        emissive: 0x06b6d4,
        emissiveIntensity: 0.9,
      }),
    );
    hubInner.position.copy(HUB_POS);
    backdropGroup.add(hubOuter, hubInner);

    const hubEl = document.createElement("div");
    hubEl.className =
      "pointer-events-none select-none rounded-md border border-cyan-500/40 bg-slate-950/90 px-2 py-0.5 font-mono text-[9px] font-bold tracking-wider text-cyan-300";
    hubEl.textContent = "ATG HUB · L0";
    const hubLabel = new CSS2DObject(hubEl);
    hubLabel.position.set(HUB_POS.x, HUB_POS.y + 1.05, HUB_POS.z);
    backdropGroup.add(hubLabel);

    const graphGroup = new THREE.Group();
    scene.add(graphGroup);
    graphGroupRef.current = graphGroup;

    // Raycasting
    const raycaster = new THREE.Raycaster();
    const pointer = new THREE.Vector2();
    let downX = 0;
    let downY = 0;

    const updatePointer = (ev: PointerEvent) => {
      const rect = renderer.domElement.getBoundingClientRect();
      pointer.set(
        ((ev.clientX - rect.left) / rect.width) * 2 - 1,
        -((ev.clientY - rect.top) / rect.height) * 2 + 1,
      );
    };

    const handlePointerMove = (ev: PointerEvent) => {
      updatePointer(ev);
      raycaster.setFromCamera(pointer, camera);
      const hits = raycaster.intersectObjects(pickMeshesRef.current, false);
      if (hits.length > 0) {
        const sid = String(hits[0].object.userData.sessionId ?? "");
        renderer.domElement.style.cursor = "pointer";
        if (hoveredIdRef.current !== sid) {
          hoveredIdRef.current = sid;
          setHoveredRec(recByIdRef.current.get(sid) ?? null);
        }
      } else {
        renderer.domElement.style.cursor = "grab";
        if (hoveredIdRef.current !== null) {
          hoveredIdRef.current = null;
          setHoveredRec(null);
        }
      }
    };

    const handlePointerDown = (ev: PointerEvent) => {
      downX = ev.clientX;
      downY = ev.clientY;
    };

    const handlePointerUp = (ev: PointerEvent) => {
      if (Math.hypot(ev.clientX - downX, ev.clientY - downY) > 6) return;
      updatePointer(ev);
      raycaster.setFromCamera(pointer, camera);
      const hits = raycaster.intersectObjects(pickMeshesRef.current, false);
      if (hits.length > 0) {
        const sid = String(hits[0].object.userData.sessionId ?? "");
        const rec = recByIdRef.current.get(sid);
        if (rec) {
          targetLookAtRef.current.set(
            rec.position.x * 0.5,
            rec.position.y * 0.35,
            rec.position.z * 0.5,
          );
          onSelectRef.current(sid);
        }
      }
    };

    renderer.domElement.addEventListener("pointermove", handlePointerMove);
    renderer.domElement.addEventListener("pointerdown", handlePointerDown);
    renderer.domElement.addEventListener("pointerup", handlePointerUp);

    const ro = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (!entry) return;
      const w = Math.max(entry.contentRect.width, 280);
      const h = Math.max(entry.contentRect.height, 260);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      renderer.setSize(w, h);
      labelRenderer.setSize(w, h);
    });
    ro.observe(container);

    const timer = new THREE.Timer();
    timer.connect(document);

    renderer.setAnimationLoop(() => {
      timer.update();
      const delta = timer.getDelta();
      const elapsed = timer.getElapsed();
      const reduceMotion = reducedMotionRef.current;

      if (!reduceMotion) {
        hubOuter.rotation.y += delta * 0.3;
        hubInner.scale.setScalar(1 + Math.sin(elapsed * 2.0) * 0.05);
      } else {
        hubInner.scale.setScalar(1);
      }

      controls.autoRotate = reduceMotion ? false : autoOrbitRef.current;
      controls.target.lerp(
        targetLookAtRef.current,
        reduceMotion ? 1 : Math.min(1, delta * 3.5),
      );
      controls.update(delta);

      const hoveredRecNow = hoveredIdRef.current
        ? recByIdRef.current.get(hoveredIdRef.current)
        : null;
      const focusFamily = hoveredRecNow?.familyRootId ?? selectedFamilyRef.current;

      for (const orb of orbsRef.current) {
        const inFamily = focusFamily ? orb.familyRootId === focusFamily : true;
        const hovered = hoveredIdRef.current === orb.sessionId;
        const bob = !reduceMotion && orb.isActive ? Math.sin(elapsed * 2.2 + orb.phase) * 0.1 : 0;
        orb.mesh.position.y = orb.baseY + bob;

        orb.mat.opacity = inFamily ? 1.0 : 0.24;
        orb.mat.emissiveIntensity = hovered
          ? 1.25
          : inFamily
            ? orb.baseEmissive
            : orb.baseEmissive * 0.35;

        if (!reduceMotion) {
          if (orb.halo) {
            orb.halo.rotation.z += delta * (orb.isActive ? 1.4 : 0.4);
          }
          if (orb.reticle) {
            orb.reticle.rotation.z -= delta * 0.9;
          }
        }
        if (orb.label) {
          orb.label.visible =
            hovered ||
            (focusFamily !== null && inFamily) ||
            (focusFamily === null && (orb.isActive || orb.isSelected));
        }
      }

      for (const edge of edgesRef.current) {
        const inFamily = focusFamily ? edge.familyRootId === focusFamily : true;
        edge.mat.opacity = inFamily
          ? edge.isParentChild
            ? 0.92
            : Math.max(edge.baseOpacity, 0.42)
          : 0.07;
      }

      for (const pulse of pulsesRef.current) {
        const inFamily = focusFamily ? pulse.familyRootId === focusFamily : true;
        pulse.mesh.visible = inFamily && !reduceMotion;
        if (!reduceMotion) {
          const t = (elapsed * pulse.speed + pulse.offset) % 1;
          pulse.curve.getPoint(t, pulse.mesh.position);
        }
      }

      renderer.render(scene, camera);
      labelRenderer.render(scene, camera);
    });

    return () => {
      renderer.setAnimationLoop(null);
      timer.dispose();
      ro.disconnect();
      controls.dispose();
      renderer.domElement.removeEventListener("pointermove", handlePointerMove);
      renderer.domElement.removeEventListener("pointerdown", handlePointerDown);
      renderer.domElement.removeEventListener("pointerup", handlePointerUp);
      disposeGroup(graphGroup);
      disposeGroup(backdropGroup);
      renderer.dispose();
      if (renderer.domElement.parentNode === container) {
        container.removeChild(renderer.domElement);
      }
      if (labelRenderer.domElement.parentNode === container) {
        container.removeChild(labelRenderer.domElement);
      }
      graphGroupRef.current = null;
      controlsRef.current = null;
      cameraRef.current = null;
    };
  }, []);

  // Rebuild hierarchical constellation whenever sessions or selection changes.
  useEffect(() => {
    const group = graphGroupRef.current;
    if (!group) return;

    disposeGroup(group);
    const nextPick: THREE.Mesh[] = [];
    const nextOrbs: AnimatedOrb[] = [];
    const nextEdges: EdgeVisual[] = [];
    const nextPulses: AnimatedPulse[] = [];
    const recMap = new Map<string, NodeRecord>();

    discs.forEach((disc) => {
      const geo = new THREE.RingGeometry(disc.radius - 0.06, disc.radius, 48);
      geo.rotateX(-Math.PI / 2);
      const mat = new THREE.MeshBasicMaterial({
        color: disc.colorHex,
        transparent: true,
        opacity: 0.32,
        side: THREE.DoubleSide,
      });
      const mesh = new THREE.Mesh(geo, mat);
      mesh.position.copy(disc.center);
      group.add(mesh);
      nextEdges.push({
        mesh,
        mat,
        familyRootId: disc.familyRootId,
        isParentChild: true,
        baseOpacity: 0.32,
      });
    });

    records.forEach((rec, idx) => {
      recMap.set(rec.session.session_id, rec);

      const geo = new THREE.SphereGeometry(rec.radius, 24, 24);
      const baseEmissive = rec.isActive ? 0.9 : rec.isSelected ? 0.7 : 0.32;
      const mat = new THREE.MeshStandardMaterial({
        color: rec.colorHex,
        emissive: rec.colorHex,
        emissiveIntensity: baseEmissive,
        roughness: 0.28,
        metalness: 0.32,
        transparent: true,
        opacity: 1.0,
      });
      const mesh = new THREE.Mesh(geo, mat);
      mesh.position.copy(rec.position);
      mesh.userData.sessionId = rec.session.session_id;
      group.add(mesh);
      nextPick.push(mesh);

      let halo: THREE.Mesh | undefined;
      if (rec.isActive) {
        const haloGeo = new THREE.TorusGeometry(rec.radius * 1.5, 0.025, 10, 48);
        const haloMat = new THREE.MeshBasicMaterial({
          color: rec.colorHex,
          transparent: true,
          opacity: 0.85,
        });
        halo = new THREE.Mesh(haloGeo, haloMat);
        halo.rotation.x = Math.PI * 0.44;
        mesh.add(halo);
      }

      let reticle: THREE.Mesh | undefined;
      if (rec.isSelected) {
        const retGeo = new THREE.TorusGeometry(rec.radius * 1.9, 0.032, 10, 48);
        const retMat = new THREE.MeshBasicMaterial({
          color: 0xffffff,
          transparent: true,
          opacity: 0.95,
        });
        reticle = new THREE.Mesh(retGeo, retMat);
        reticle.rotation.x = Math.PI * 0.5;
        mesh.add(reticle);
      }

      const label = new CSS2DObject(createLabelElement(rec, locale));
      label.position.set(0, rec.radius + 0.45, 0);
      label.visible = rec.isActive || rec.isSelected;
      mesh.add(label);

      nextOrbs.push({
        mesh,
        mat,
        halo,
        reticle,
        label,
        baseY: rec.position.y,
        phase: idx * 0.85,
        isActive: rec.isActive,
        isSelected: rec.isSelected,
        sessionId: rec.session.session_id,
        familyRootId: rec.familyRootId,
        baseEmissive,
      });

      if (rec.parentPosition) {
        const start = rec.parentPosition.clone();
        const end = rec.position.clone();
        const mid = start.clone().lerp(end, 0.5);
        mid.y += rec.isSubagent ? 0.25 : 0.7;
        const curve = new THREE.QuadraticBezierCurve3(start, mid, end);

        if (rec.isSubagent) {
          const tubeGeo = new THREE.TubeGeometry(curve, 20, 0.045, 8, false);
          const tubeMat = new THREE.MeshBasicMaterial({
            color: COLOR_SUBAGENT,
            transparent: true,
            opacity: 0.85,
          });
          const tube = new THREE.Mesh(tubeGeo, tubeMat);
          group.add(tube);
          nextEdges.push({
            mesh: tube,
            mat: tubeMat,
            familyRootId: rec.familyRootId,
            isParentChild: true,
            baseOpacity: 0.85,
          });

          const bead = new THREE.Mesh(
            new THREE.SphereGeometry(0.095, 10, 10),
            new THREE.MeshBasicMaterial({ color: 0xffffff }),
          );
          group.add(bead);
          nextPulses.push({
            mesh: bead,
            curve,
            speed: rec.isActive ? 0.65 : 0.3,
            offset: (idx * 0.29) % 1,
            familyRootId: rec.familyRootId,
          });
        } else {
          const pts = curve.getPoints(20);
          const lineGeo = new THREE.BufferGeometry().setFromPoints(pts);
          const baseOp = rec.isActive || rec.isSelected ? 0.42 : 0.14;
          const lineMat = new THREE.LineBasicMaterial({
            color: rec.colorHex,
            transparent: true,
            opacity: baseOp,
          });
          const line = new THREE.Line(lineGeo, lineMat);
          group.add(line);
          nextEdges.push({
            mesh: line,
            mat: lineMat,
            familyRootId: rec.familyRootId,
            isParentChild: false,
            baseOpacity: baseOp,
          });
        }
      }
    });

    pickMeshesRef.current = nextPick;
    orbsRef.current = nextOrbs;
    edgesRef.current = nextEdges;
    pulsesRef.current = nextPulses;
    recByIdRef.current = recMap;
  }, [records, discs, locale]);

  const peekRec = hoveredRec ?? selectedRec;
  const peekSession = peekRec?.session ?? null;
  const peekPhase = peekSession ? resolveActivityPhase(peekSession) : "idle";
  const peekFiles = (peekSession?.active_files ?? []).slice(0, 3);
  const peekMission = peekSession ? getMissionChip(peekSession) : "";
  const peekDescendants = peekSession ? collectSubtreeDescendants(peekSession) : [];

  if (webglError) {
    return (
      <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-6 text-center text-xs text-slate-300">
        {t("topo.webglFallback", { error: webglError })}
      </div>
    );
  }

  return (
    <div className="relative overflow-hidden rounded-2xl border border-slate-800 bg-[radial-gradient(ellipse_at_top,_#0c1e3e_0%,_#020617_78%)] shadow-2xl">
      {/* Top Overlay Legend & Camera Controls */}
      <div className="pointer-events-none absolute inset-x-0 top-0 z-10 flex flex-wrap items-center justify-between gap-2 p-3">
        <div className="pointer-events-auto flex flex-wrap items-center gap-2 rounded-xl border border-slate-800/90 bg-slate-950/85 px-3 py-1.5 text-[10.5px] text-slate-300 backdrop-blur">
          <span className="font-semibold text-cyan-300">{t("topo.legendTitle")}</span>
          <span>{t("topo.legendDesc")}</span>
        </div>

        <div className="pointer-events-auto flex items-center gap-1.5">
          <button
            type="button"
            disabled={prefersReducedMotion}
            aria-pressed={!prefersReducedMotion && autoOrbit}
            onClick={() => setAutoOrbit((v) => !v)}
            className={`inline-flex items-center gap-1 rounded-xl border px-2.5 py-1.5 text-[10.5px] font-medium backdrop-blur transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400 focus-visible:ring-offset-2 focus-visible:ring-offset-slate-950 disabled:cursor-not-allowed disabled:opacity-60 ${
              !prefersReducedMotion && autoOrbit
                ? "border-cyan-500/50 bg-cyan-500/20 text-cyan-200"
                : "border-slate-700 bg-slate-950/85 text-slate-300 hover:text-white"
            }`}
          >
            <Compass className="h-3 w-3" aria-hidden="true" />
            <span>
              {prefersReducedMotion
                ? t("topo.reducedMotion")
                : autoOrbit
                  ? t("topo.autoOrbit")
                  : t("topo.pausedOrbit")}
            </span>
          </button>
          <button
            type="button"
            onClick={resetCamera}
            className="inline-flex items-center gap-1 rounded-xl border border-slate-700 bg-slate-950/85 px-2.5 py-1.5 text-[10.5px] font-medium text-slate-200 backdrop-blur hover:bg-slate-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400 focus-visible:ring-offset-2 focus-visible:ring-offset-slate-950"
          >
            <RotateCcw className="h-3 w-3" aria-hidden="true" />
            <span>{t("topo.resetView")}</span>
          </button>
        </div>
      </div>

      {/* Three.js Canvas Mount */}
      <div ref={containerRef} className={`relative w-full ${heightClass}`} />

      {/* Bottom-Left Work-Centric HUD */}
      {peekSession && (
        <div className="pointer-events-none absolute bottom-3 left-3 right-3 z-10 max-w-xl rounded-xl border border-slate-700/80 bg-slate-950/92 p-3 text-xs backdrop-blur-md">
          <div className="flex flex-wrap items-center gap-2">
            <AgentIcon
              source={peekSession.source}
              isSubagent={peekSession.is_subagent}
              agentType={peekSession.agent_type}
              role={peekSession.role}
              status={peekSession.status}
              size="xs"
              decorative
            />
            <ActivityPhaseBadge phase={peekPhase} surface="dark" size="xs" />
            <span className="min-w-0 flex-1 truncate font-bold text-slate-50">
              {getWorkHeadline(peekSession, locale)}
            </span>
            {peekSession.steps_total > 0 && (
              <span className="shrink-0 font-mono text-[10.5px] font-semibold tabular-nums text-emerald-300">
                {t("topo.progress", {
                  done: peekSession.steps_done,
                  total: peekSession.steps_total,
                })}
              </span>
            )}
          </div>

          {peekMission && (
            <div className="mt-1 truncate font-mono text-[10.5px] text-slate-400">
              {peekMission}
            </div>
          )}

          {/* Explicit Creator <-> Subagent Relationship Line */}
          {peekRec?.parentSession ? (
            <div className="mt-1 flex items-center gap-1.5 text-[11px] text-fuchsia-300">
              <GitBranch className="h-3 w-3 shrink-0" aria-hidden="true" />
              <span className="truncate">
                {t("topo.createdBy")}
                <strong>{getWorkHeadline(peekRec.parentSession, locale)}</strong>
              </span>
            </div>
          ) : peekDescendants.length > 0 ? (
            <div className="mt-1 flex items-center gap-1.5 text-[11px] text-fuchsia-300">
              <GitBranch className="h-3 w-3 shrink-0" aria-hidden="true" />
              <span className="truncate">
                {t("topo.spawnedSubagents", { count: peekDescendants.length })}
                {peekDescendants
                  .map(({ session: c }) => c.role || c.agent_type || getWorkHeadline(c, locale))
                  .join(" · ")}
              </span>
            </div>
          ) : null}

          {peekFiles.length > 0 && (
            <div className="mt-1.5 flex flex-wrap items-center gap-1">
              {peekFiles.map((f) => (
                <span
                  key={f}
                  className="inline-flex max-w-[160px] items-center gap-1 rounded border border-slate-700 bg-slate-900/90 px-1.5 py-0.5 font-mono text-[10px] text-cyan-200"
                >
                  <FileCode2 className="h-2.5 w-2.5 shrink-0 text-cyan-400" aria-hidden="true" />
                  <span className="truncate">{f}</span>
                </span>
              ))}
            </div>
          )}

          {peekSession.current_thought && (
            <div className="mt-1.5 flex items-start gap-1.5 text-[11px] text-indigo-200">
              <Brain className="mt-0.5 h-3 w-3 shrink-0 text-indigo-300" aria-hidden="true" />
              <span className="line-clamp-2 leading-snug">{peekSession.current_thought}</span>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
