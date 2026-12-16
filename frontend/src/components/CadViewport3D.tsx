import { useEffect, useRef, useState } from 'react'
import * as THREE from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'
import { STLLoader } from 'three/examples/jsm/loaders/STLLoader.js'
import {
  Box,
  Camera,
  Crosshair,
  Eye,
  Grid,
  Layers,
  Maximize,
  Printer,
  RefreshCw,
  RotateCcw,
  Ruler,
  Scissors,
  Sparkles,
  Sun,
  X,
} from 'lucide-react'

export interface SurfacePickPoint {
  x: number
  y: number
  z: number
  nx: number
  ny: number
  nz: number
}

interface CadViewport3DProps {
  stlUrl: string | null
  glbUrl?: string | null
  reloadKey: string | number
  title?: string
  units?: 'mm' | 'cm' | 'in'
  hiddenParts?: string[]
  onPartsDetected?: (parts: string[]) => void
  pickMode?: boolean
  onTogglePickMode?: () => void
  onSurfacePick?: (pick: SurfacePickPoint) => void
}

interface MeasureResult {
  p1: [number, number, number]
  p2: [number, number, number]
  distMm: number
  dxMm: number
  dyMm: number
  dzMm: number
}

const PAINT_SWATCHES: Array<{ id: string; label: string; hex: string }> = [
  { id: 'crimson', label: 'Crimson', hex: '#dc2626' },
  { id: 'cobalt', label: 'Cobalt', hex: '#2563eb' },
  { id: 'emerald', label: 'Emerald', hex: '#10b981' },
  { id: 'sunset', label: 'Sunset', hex: '#f97316' },
  { id: 'pearl', label: 'Pearl', hex: '#e2e8f0' },
  { id: 'gunmetal', label: 'Gunmetal', hex: '#475569' },
]

function fmtMeasure(mm: number, unit: 'mm' | 'cm' | 'in'): string {
  if (unit === 'cm') return `${(mm / 10).toFixed(2)} cm`
  if (unit === 'in') return `${(mm / 25.4).toFixed(3)} in`
  return `${mm.toFixed(2)} mm`
}

export function CadViewport3D({
  stlUrl,
  glbUrl,
  reloadKey,
  title,
  units = 'mm',
  hiddenParts = [],
  onPartsDetected,
  pickMode = false,
  onTogglePickMode,
  onSurfacePick,
}: CadViewport3DProps) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const [wireframe, setWireframe] = useState(false)
  const [showEdges, setShowEdges] = useState(true)
  const [shading, setShading] = useState<'showroom' | 'clay' | 'xray'>('showroom')
  const [envTheme, setEnvTheme] = useState<'dark' | 'studio' | 'blueprint'>('dark')
  const [paintHex, setPaintHex] = useState<string>('#dc2626')
  const [autoRotate, setAutoRotate] = useState(true)
  const [showBBox, setShowBBox] = useState(false)
  const [showPrintBed, setShowPrintBed] = useState(false)
  const [sectionAxis, setSectionAxis] = useState<'off' | 'x' | 'y' | 'z'>('off')
  const [sectionPos, setSectionPos] = useState<number>(50) // 0..100%

  // Fusion 360 Pro Viewport Controls
  const [isOrtho, setIsOrtho] = useState(false)
  const [measureMode, setMeasureMode] = useState(false)
  const [measurePending, setMeasurePending] = useState<[number, number, number] | null>(null)
  const [measureResult, setMeasureResult] = useState<MeasureResult | null>(null)
  const [explodeFactor, setExplodeFactor] = useState<number>(0) // 0..100%

  const [loading, setLoading] = useState(false)
  const [loadErr, setLoadErr] = useState<string | null>(null)

  const rootGroupRef = useRef<THREE.Group | null>(null)
  const controlsRef = useRef<OrbitControls | null>(null)
  const perspCameraRef = useRef<THREE.PerspectiveCamera | null>(null)
  const orthoCameraRef = useRef<THREE.OrthographicCamera | null>(null)
  const activeCameraRef = useRef<THREE.PerspectiveCamera | THREE.OrthographicCamera | null>(null)
  const rendererRef = useRef<THREE.WebGLRenderer | null>(null)
  const sceneRef = useRef<THREE.Scene | null>(null)
  const floorRef = useRef<THREE.Mesh | null>(null)
  const bboxHelperRef = useRef<THREE.Box3Helper | null>(null)
  const printBedRef = useRef<THREE.LineLoop | null>(null)
  const measureGroupRef = useRef<THREE.Group | null>(null)
  const clipPlaneRef = useRef<THREE.Plane>(new THREE.Plane(new THREE.Vector3(-1, 0, 0), 999))
  const modelBoundsRef = useRef<THREE.Box3>(new THREE.Box3())
  const modelMetricsRef = useRef<{ dist: number; centerY: number; maxDim: number }>({
    dist: 220,
    centerY: 20,
    maxDim: 120,
  })

  // Keep latest measureMode, pickMode & first picked point in refs for DOM click handler
  const measureModeRef = useRef(measureMode)
  measureModeRef.current = measureMode
  const pickModeRef = useRef(pickMode)
  pickModeRef.current = pickMode
  const onSurfacePickRef = useRef(onSurfacePick)
  onSurfacePickRef.current = onSurfacePick
  const measureP1Ref = useRef<THREE.Vector3 | null>(null)

  const syncOrthoFrustum = (width: number, height: number) => {
    const ortho = orthoCameraRef.current
    if (!ortho) return
    const aspect = Math.max(width / Math.max(height, 1), 0.2)
    const halfH = Math.max(modelMetricsRef.current.maxDim * 0.82, 40)
    ortho.left = -halfH * aspect
    ortho.right = halfH * aspect
    ortho.top = halfH
    ortho.bottom = -halfH
    ortho.near = -2000
    ortho.far = 4000
    ortho.updateProjectionMatrix()
  }

  const clearMeasurementGraphics = () => {
    measureP1Ref.current = null
    setMeasurePending(null)
    setMeasureResult(null)
    const mg = measureGroupRef.current
    if (!mg) return
    while (mg.children.length > 0) {
      const child = mg.children[0]
      mg.remove(child)
    }
  }

  const drawMeasurementOverlay = (p1: THREE.Vector3, p2?: THREE.Vector3) => {
    const mg = measureGroupRef.current
    if (!mg) return
    while (mg.children.length > 0) {
      mg.remove(mg.children[0])
    }
    const r = Math.max(modelMetricsRef.current.maxDim * 0.015, 1.1)
    const pinGeo = new THREE.SphereGeometry(r, 16, 16)
    const pin1 = new THREE.Mesh(
      pinGeo,
      new THREE.MeshBasicMaterial({ color: '#22d3ee', depthTest: false }),
    )
    pin1.position.copy(p1)
    pin1.renderOrder = 999
    mg.add(pin1)

    if (p2) {
      const pin2 = new THREE.Mesh(
        pinGeo,
        new THREE.MeshBasicMaterial({ color: '#f59e0b', depthTest: false }),
      )
      pin2.position.copy(p2)
      pin2.renderOrder = 999
      mg.add(pin2)

      const lineGeo = new THREE.BufferGeometry().setFromPoints([p1, p2])
      const line = new THREE.Line(
        lineGeo,
        new THREE.LineBasicMaterial({ color: '#38bdf8', depthTest: false }),
      )
      line.renderOrder = 998
      mg.add(line)
    }
  }

  const applyShadingToGroup = (
    group: THREE.Group,
    mode: 'showroom' | 'clay' | 'xray',
    wire: boolean,
    edgesOn: boolean,
    carPaintHex: string,
    activeClipPlanes: THREE.Plane[],
    hiddenList: string[],
  ) => {
    const hiddenSet = new Set(hiddenList)
    group.traverse((obj) => {
      if (obj instanceof THREE.LineSegments && obj.userData.isEdgeOverlay) {
        const parentPart = String(obj.userData.partName || '')
        obj.visible = edgesOn && !wire && !hiddenSet.has(parentPart)
        const lm = obj.material as THREE.LineBasicMaterial
        lm.clippingPlanes = activeClipPlanes
        lm.color.set(mode === 'clay' ? '#1e293b' : mode === 'xray' ? '#67e8f9' : '#020617')
        lm.opacity = mode === 'clay' ? 0.58 : 0.42
        lm.needsUpdate = true
        return
      }
      if (!(obj instanceof THREE.Mesh)) return
      const partName = String(obj.userData.partName || obj.userData.cadMaterial || 'solid')
      obj.visible = !hiddenSet.has(partName)

      const tag = String(obj.userData.cadMaterial || obj.name || 'paint').toLowerCase()
      const orig = obj.userData.origPbr as THREE.MeshPhysicalMaterial | undefined
      const side = activeClipPlanes.length > 0 ? THREE.DoubleSide : THREE.FrontSide

      if (mode === 'clay') {
        obj.material = new THREE.MeshStandardMaterial({
          color: '#cbd5e1',
          metalness: 0.06,
          roughness: 0.78,
          wireframe: wire,
          clippingPlanes: activeClipPlanes,
          side,
        })
      } else if (mode === 'xray') {
        obj.material = new THREE.MeshPhysicalMaterial({
          color: '#22d3ee',
          metalness: 0.2,
          roughness: 0.2,
          transparent: true,
          opacity: 0.42,
          wireframe: wire,
          clippingPlanes: activeClipPlanes,
          side,
        })
      } else if (orig) {
        const mat = orig.clone()
        mat.wireframe = wire
        mat.clippingPlanes = activeClipPlanes
        mat.side = side
        if (tag === 'paint' || tag.startsWith('paint_')) {
          mat.color.set(carPaintHex)
          mat.clearcoat = 1.0
          mat.clearcoatRoughness = 0.06
        }
        obj.material = mat
      }
    })
  }

  // Update live clipping plane, shading, edges, wireframe, paint, part visibility
  useEffect(() => {
    const plane = clipPlaneRef.current
    const bb = modelBoundsRef.current
    const planes: THREE.Plane[] = []
    if (sectionAxis !== 'off' && !bb.isEmpty()) {
      const t = sectionPos / 100.0
      if (sectionAxis === 'x') {
        const v = bb.min.x + (bb.max.x - bb.min.x) * t
        plane.set(new THREE.Vector3(-1, 0, 0), v)
      } else if (sectionAxis === 'y') {
        // Three.js Y is CAD Z (vertical height)
        const v = bb.min.y + (bb.max.y - bb.min.y) * t
        plane.set(new THREE.Vector3(0, -1, 0), v)
      } else {
        // Three.js Z is CAD Y (lateral width)
        const v = bb.min.z + (bb.max.z - bb.min.z) * t
        plane.set(new THREE.Vector3(0, 0, -1), v)
      }
      planes.push(plane)
    }

    if (rootGroupRef.current) {
      applyShadingToGroup(
        rootGroupRef.current,
        shading,
        wireframe,
        showEdges,
        paintHex,
        planes,
        hiddenParts,
      )
    }
  }, [wireframe, showEdges, shading, paintHex, sectionAxis, sectionPos, hiddenParts])

  // Exploded Assembly View live offset
  useEffect(() => {
    const grp = rootGroupRef.current
    if (!grp) return
    const scale = (explodeFactor / 100.0) * Math.max(modelMetricsRef.current.maxDim * 0.42, 22)
    grp.traverse((obj) => {
      if (!(obj instanceof THREE.Mesh)) return
      const origPos = obj.userData.origPos as THREE.Vector3 | undefined
      const dir = obj.userData.explodeDir as THREE.Vector3 | undefined
      if (!origPos || !dir) return
      obj.position.set(
        origPos.x + dir.x * scale,
        origPos.y + dir.y * scale,
        origPos.z + dir.z * scale,
      )
    })
  }, [explodeFactor])

  // Switch seamlessly between Perspective & Orthographic cameras
  useEffect(() => {
    const persp = perspCameraRef.current
    const ortho = orthoCameraRef.current
    const controls = controlsRef.current
    const el = containerRef.current
    if (!persp || !ortho || !controls || !el) return

    const prevCam = activeCameraRef.current || persp
    const nextCam = isOrtho ? ortho : persp

    if (prevCam !== nextCam) {
      nextCam.position.copy(prevCam.position)
      nextCam.quaternion.copy(prevCam.quaternion)
      if (isOrtho) {
        syncOrthoFrustum(el.clientWidth || 720, el.clientHeight || 440)
        const dist = prevCam.position.distanceTo(controls.target)
        const refDist = Math.max(modelMetricsRef.current.dist, 40)
        ortho.zoom = Math.max(0.25, Math.min(4.0, refDist / Math.max(dist, 10)))
        ortho.updateProjectionMatrix()
      }
      controls.object = nextCam
      activeCameraRef.current = nextCam
      controls.update()
    }
  }, [isOrtho])

  // Update environment theme live
  useEffect(() => {
    const scene = sceneRef.current
    const floor = floorRef.current
    if (!scene || !floor) return
    const fmat = floor.material as THREE.MeshStandardMaterial
    if (envTheme === 'studio') {
      scene.background = new THREE.Color('#dce4ef')
      scene.fog = new THREE.Fog('#dce4ef', 460, 1400)
      fmat.color.set('#cfd9e6')
    } else if (envTheme === 'blueprint') {
      scene.background = new THREE.Color('#061529')
      scene.fog = new THREE.Fog('#061529', 460, 1400)
      fmat.color.set('#081e3b')
    } else {
      scene.background = new THREE.Color('#070b14')
      scene.fog = new THREE.Fog('#070b14', 420, 1400)
      fmat.color.set('#0b1222')
    }
    fmat.needsUpdate = true
  }, [envTheme])

  useEffect(() => {
    if (controlsRef.current) controlsRef.current.autoRotate = autoRotate && !measureMode
  }, [autoRotate, measureMode])

  useEffect(() => {
    if (bboxHelperRef.current) bboxHelperRef.current.visible = showBBox
  }, [showBBox])

  useEffect(() => {
    if (printBedRef.current) printBedRef.current.visible = showPrintBed
  }, [showPrintBed])

  useEffect(() => {
    const el = containerRef.current
    if (!el || (!stlUrl && !glbUrl)) return

    let disposed = false
    setLoading(true)
    setLoadErr(null)
    setExplodeFactor(0)
    clearMeasurementGraphics()

    const width = el.clientWidth || 720
    const height = el.clientHeight || 440

    const scene = new THREE.Scene()
    scene.background = new THREE.Color('#070b14')
    scene.fog = new THREE.Fog('#070b14', 420, 1400)
    sceneRef.current = scene

    const perspCamera = new THREE.PerspectiveCamera(38, width / height, 0.5, 4000)
    perspCamera.position.set(160, 100, 160)
    perspCameraRef.current = perspCamera

    const aspect = width / Math.max(height, 1)
    const orthoCamera = new THREE.OrthographicCamera(
      -100 * aspect,
      100 * aspect,
      100,
      -100,
      -2000,
      4000,
    )
    orthoCamera.position.set(160, 100, 160)
    orthoCameraRef.current = orthoCamera

    const initialCam = isOrtho ? orthoCamera : perspCamera
    activeCameraRef.current = initialCam

    const renderer = new THREE.WebGLRenderer({
      antialias: true,
      alpha: false,
      preserveDrawingBuffer: true,
    })
    renderer.setSize(width, height)
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
    renderer.shadowMap.enabled = true
    renderer.shadowMap.type = THREE.PCFSoftShadowMap
    renderer.toneMapping = THREE.ACESFilmicToneMapping
    renderer.toneMappingExposure = 1.15
    renderer.localClippingEnabled = true
    rendererRef.current = renderer
    el.innerHTML = ''
    el.appendChild(renderer.domElement)

    const pmrem = new THREE.PMREMGenerator(renderer)
    const envTex = pmrem.fromScene(new RoomEnvironment(), 0.04).texture
    scene.environment = envTex

    const controls = new OrbitControls(initialCam, renderer.domElement)
    controls.enableDamping = true
    controls.dampingFactor = 0.08
    controls.autoRotate = autoRotate && !measureMode
    controls.autoRotateSpeed = 1.2
    controls.maxPolarAngle = Math.PI * 0.495
    controlsRef.current = controls

    const hemi = new THREE.HemisphereLight('#e0f2fe', '#0f172a', 0.85)
    scene.add(hemi)

    const keyLight = new THREE.DirectionalLight('#ffffff', 2.0)
    keyLight.position.set(150, 240, 160)
    keyLight.castShadow = true
    keyLight.shadow.mapSize.set(1024, 1024)
    keyLight.shadow.camera.near = 20
    keyLight.shadow.camera.far = 700
    const sBound = 175
    keyLight.shadow.camera.left = -sBound
    keyLight.shadow.camera.right = sBound
    keyLight.shadow.camera.top = sBound
    keyLight.shadow.camera.bottom = -sBound
    keyLight.shadow.bias = -0.0005
    scene.add(keyLight)

    const rimLight = new THREE.DirectionalLight('#38bdf8', 0.95)
    rimLight.position.set(-160, 110, -140)
    scene.add(rimLight)

    // Shadow-catching showroom floor + millimeter CAD grid
    const floorGeo = new THREE.CircleGeometry(380, 64)
    floorGeo.rotateX(-Math.PI / 2)
    const floorMat = new THREE.MeshStandardMaterial({
      color: '#0b1222',
      metalness: 0.25,
      roughness: 0.65,
    })
    const floor = new THREE.Mesh(floorGeo, floorMat)
    floor.position.y = -0.15
    floor.receiveShadow = true
    scene.add(floor)
    floorRef.current = floor

    const grid = new THREE.GridHelper(260, 26, '#38bdf8', '#17233a')
    grid.position.y = -0.05
    scene.add(grid)

    // 256x256mm Standard 3D Printer Build Plate Outline
    const bedHalf = 128
    const bedPts = [
      new THREE.Vector3(-bedHalf, 0.2, -bedHalf),
      new THREE.Vector3(bedHalf, 0.2, -bedHalf),
      new THREE.Vector3(bedHalf, 0.2, bedHalf),
      new THREE.Vector3(-bedHalf, 0.2, bedHalf),
    ]
    const bedGeo = new THREE.BufferGeometry().setFromPoints(bedPts)
    const bedLine = new THREE.LineLoop(
      bedGeo,
      new THREE.LineBasicMaterial({ color: '#10b981', linewidth: 2 }),
    )
    bedLine.visible = showPrintBed
    scene.add(bedLine)
    printBedRef.current = bedLine

    // Group holding 3D Caliper Measurement Pins + Dimension Line
    const measureGroup = new THREE.Group()
    scene.add(measureGroup)
    measureGroupRef.current = measureGroup

    // 3D Raycaster click handler for Fusion-style Point-to-Point Caliper Measurement
    const raycaster = new THREE.Raycaster()
    const pointer = new THREE.Vector2()
    let pointerDownXY: [number, number] | null = null

    const onPointerDown = (ev: PointerEvent) => {
      pointerDownXY = [ev.clientX, ev.clientY]
    }
    const onPointerUp = (ev: PointerEvent) => {
      if ((!measureModeRef.current && !pickModeRef.current) || !rootGroupRef.current || !activeCameraRef.current) return
      if (pointerDownXY) {
        const moveDist = Math.hypot(ev.clientX - pointerDownXY[0], ev.clientY - pointerDownXY[1])
        if (moveDist > 6) return // ignore orbit drags
      }
      const rect = renderer.domElement.getBoundingClientRect()
      pointer.x = ((ev.clientX - rect.left) / rect.width) * 2 - 1
      pointer.y = -((ev.clientY - rect.top) / rect.height) * 2 + 1
      raycaster.setFromCamera(pointer, activeCameraRef.current)

      const targetMeshes: THREE.Mesh[] = []
      rootGroupRef.current.traverse((o) => {
        if (o instanceof THREE.Mesh && o.visible) targetMeshes.push(o)
      })
      const hits = raycaster.intersectObjects(targetMeshes, false)
      if (!hits.length) return
      const hit = hits[0]
      const pt = hit.point.clone()

      if (pickModeRef.current && onSurfacePickRef.current) {
        // Compute world-space outward surface normal and convert Three.js Y-up -> CAD Z-up
        const nLocal = hit.face ? hit.face.normal.clone() : new THREE.Vector3(0, 1, 0)
        const nMat = new THREE.Matrix3().getNormalMatrix(hit.object.matrixWorld)
        const nWorld = nLocal.applyMatrix3(nMat).normalize()
        drawMeasurementOverlay(pt, pt.clone().addScaledVector(nWorld, 14))
        onSurfacePickRef.current({
          x: Number(pt.x.toFixed(2)),
          y: Number((-pt.z).toFixed(2)),
          z: Number(pt.y.toFixed(2)),
          nx: Number(nWorld.x.toFixed(3)),
          ny: Number((-nWorld.z).toFixed(3)),
          nz: Number(nWorld.y.toFixed(3)),
        })
        return
      }

      if (!measureP1Ref.current) {
        measureP1Ref.current = pt
        setMeasurePending([pt.x, -pt.z, pt.y]) // Convert Three.js Y-up back to CAD Z-up
        setMeasureResult(null)
        drawMeasurementOverlay(pt)
      } else {
        const p1 = measureP1Ref.current
        const distMm = p1.distanceTo(pt)
        const dxMm = Math.abs(pt.x - p1.x)
        const dyMm = Math.abs(-pt.z - -p1.z)
        const dzMm = Math.abs(pt.y - p1.y)
        drawMeasurementOverlay(p1, pt)
        setMeasureResult({
          p1: [p1.x, -p1.z, p1.y],
          p2: [pt.x, -pt.z, pt.y],
          distMm,
          dxMm,
          dyMm,
          dzMm,
        })
        setMeasurePending(null)
        measureP1Ref.current = null
      }
    }

    renderer.domElement.addEventListener('pointerdown', onPointerDown)
    renderer.domElement.addEventListener('pointerup', onPointerUp)

    const finalizeAndFrame = (group: THREE.Group) => {
      if (disposed) return
      group.rotation.x = -Math.PI / 2
      group.updateMatrixWorld(true)

      const box = new THREE.Box3().setFromObject(group)
      const center = new THREE.Vector3()
      const size = new THREE.Vector3()
      box.getCenter(center)
      box.getSize(size)
      group.position.set(-center.x, -box.min.y, -center.z)
      group.updateMatrixWorld(true)

      const groundedBox = new THREE.Box3().setFromObject(group)
      modelBoundsRef.current = groundedBox

      // Compute explode vectors & attach Fusion Shaded-with-Visible-Edges LineSegments
      const meshes: THREE.Mesh[] = []
      const detectedParts: string[] = []
      const asmCenterLocal = new THREE.Vector3()
      let countLocal = 0

      group.traverse((obj) => {
        if (!(obj instanceof THREE.Mesh)) return
        meshes.push(obj)
        obj.geometry.computeBoundingBox()
        const mb = obj.geometry.boundingBox
        if (mb) {
          const mc = new THREE.Vector3()
          mb.getCenter(mc)
          asmCenterLocal.add(mc)
          countLocal += 1
        }
      })
      if (countLocal > 0) asmCenterLocal.divideScalar(countLocal)

      meshes.forEach((mesh, idx) => {
        const pName = String(mesh.userData.partName || mesh.userData.cadMaterial || `part_${idx + 1}`)
        mesh.userData.partName = pName
        if (!detectedParts.includes(pName)) detectedParts.push(pName)

        mesh.userData.origPos = mesh.position.clone()
        const mb = mesh.geometry.boundingBox
        const mc = new THREE.Vector3()
        if (mb) mb.getCenter(mc)
        const dir = mc.sub(asmCenterLocal)
        if (dir.lengthSq() < 1e-4) {
          // Deterministic radial fallback for concentric parts
          const angle = (idx / Math.max(meshes.length, 1)) * Math.PI * 2
          dir.set(Math.cos(angle) * 0.5, Math.sin(angle) * 0.5, 0.35 + idx * 0.15)
        } else {
          dir.normalize()
        }
        mesh.userData.explodeDir = dir

        // Attach Shaded-with-Edges crisp crease lines (Fusion 360 signature look)
        const edgesGeo = new THREE.EdgesGeometry(mesh.geometry, 26)
        const edgesMat = new THREE.LineBasicMaterial({
          color: '#020617',
          transparent: true,
          opacity: 0.42,
        })
        const edgeLines = new THREE.LineSegments(edgesGeo, edgesMat)
        edgeLines.userData.isEdgeOverlay = true
        edgeLines.userData.partName = pName
        edgeLines.visible = showEdges && !wireframe
        mesh.add(edgeLines)
      })

      if (onPartsDetected) onPartsDetected(detectedParts)

      if (bboxHelperRef.current) {
        scene.remove(bboxHelperRef.current)
        bboxHelperRef.current = null
      }
      if (rootGroupRef.current) {
        scene.remove(rootGroupRef.current)
        rootGroupRef.current = null
      }

      const bbHelper = new THREE.Box3Helper(groundedBox, new THREE.Color('#38bdf8'))
      bbHelper.visible = showBBox
      scene.add(bbHelper)
      bboxHelperRef.current = bbHelper

      scene.add(group)
      rootGroupRef.current = group
      applyShadingToGroup(group, shading, wireframe, showEdges, paintHex, [], hiddenParts)

      const maxDim = Math.max(size.x, size.y, size.z, 30)
      const dist = maxDim * 1.75
      const centerY = size.y * 0.42
      modelMetricsRef.current = { dist, centerY, maxDim }

      syncOrthoFrustum(el.clientWidth || 720, el.clientHeight || 440)
      perspCamera.position.set(dist * 0.85, dist * 0.48, dist * 0.88)
      orthoCamera.position.set(dist * 0.85, dist * 0.48, dist * 0.88)
      orthoCamera.zoom = 1.0
      orthoCamera.updateProjectionMatrix()
      controls.target.set(0, centerY, 0)
      controls.update()
      setLoading(false)
    }

    const loadStlFallback = () => {
      if (!stlUrl) {
        setLoadErr('No 3D model URL provided.')
        setLoading(false)
        return
      }
      const stlLoader = new STLLoader()
      stlLoader.load(
        `${stlUrl}?t=${reloadKey}`,
        (geometry) => {
          if (disposed) return
          geometry.computeVertexNormals()
          const pbr = new THREE.MeshPhysicalMaterial({
            color: paintHex,
            metalness: 0.52,
            roughness: 0.24,
            clearcoat: 1.0,
            clearcoatRoughness: 0.08,
          })
          const mesh = new THREE.Mesh(geometry, pbr)
          mesh.castShadow = true
          mesh.receiveShadow = true
          mesh.userData.cadMaterial = 'paint'
          mesh.userData.partName = 'solid_body'
          mesh.userData.origPbr = pbr
          const grp = new THREE.Group()
          grp.add(mesh)
          finalizeAndFrame(grp)
        },
        undefined,
        () => {
          if (!disposed) {
            setLoadErr('Could not load 3D CAD geometry.')
            setLoading(false)
          }
        },
      )
    }

    if (glbUrl) {
      const gltfLoader = new GLTFLoader()
      gltfLoader.load(
        `${glbUrl}?t=${reloadKey}`,
        (gltf) => {
          if (disposed) return
          const grp = new THREE.Group()
          let meshIdx = 0
          gltf.scene.traverse((obj) => {
            if (!(obj instanceof THREE.Mesh)) return
            meshIdx += 1
            const srcMat = obj.material as THREE.MeshStandardMaterial
            const rawTag = [srcMat?.name || '', obj.name || '', obj.parent?.name || '']
              .join(' ')
              .toLowerCase()

            let matName = 'paint'
            if (rawTag.includes('rubber') || rawTag.includes('tire')) matName = 'rubber'
            else if (rawTag.includes('alloy') || rawTag.includes('rim')) matName = 'alloy'
            else if (rawTag.includes('chrome')) matName = 'chrome'
            else if (rawTag.includes('glass') || rawTag.includes('greenhouse')) matName = 'glass'
            else if (
              rawTag.includes('carbon') ||
              rawTag.includes('axle') ||
              rawTag.includes('spoiler')
            )
              matName = 'carbon'
            else if (rawTag.includes('headlight')) matName = 'headlight'
            else if (rawTag.includes('taillight')) matName = 'taillight'

            const cleanPartName =
              (obj.name && !obj.name.toLowerCase().startsWith('mesh') && obj.name) ||
              (srcMat?.name && srcMat.name.replace(/^mat_/, '')) ||
              `${matName}_${meshIdx}`

            let pbr: THREE.MeshPhysicalMaterial
            if (matName === 'rubber') {
              pbr = new THREE.MeshPhysicalMaterial({
                color: new THREE.Color('#101217'),
                metalness: 0.02,
                roughness: 0.92,
                envMapIntensity: 0.25,
              })
            } else if (matName === 'carbon') {
              pbr = new THREE.MeshPhysicalMaterial({
                color: new THREE.Color('#171b24'),
                metalness: 0.28,
                roughness: 0.48,
                clearcoat: 0.25,
                clearcoatRoughness: 0.35,
                envMapIntensity: 0.55,
              })
            } else if (matName === 'alloy' || matName === 'chrome') {
              pbr = new THREE.MeshPhysicalMaterial({
                color: new THREE.Color(matName === 'chrome' ? '#f1f5f9' : '#dce4ee'),
                metalness: matName === 'chrome' ? 0.98 : 0.92,
                roughness: matName === 'chrome' ? 0.08 : 0.18,
                envMapIntensity: 1.35,
              })
            } else if (matName === 'glass') {
              pbr = new THREE.MeshPhysicalMaterial({
                color: new THREE.Color('#09111f'),
                metalness: 0.18,
                roughness: 0.05,
                clearcoat: 1.0,
                clearcoatRoughness: 0.03,
                envMapIntensity: 1.6,
              })
            } else if (matName === 'headlight' || matName === 'taillight') {
              const isTail = matName === 'taillight'
              pbr = new THREE.MeshPhysicalMaterial({
                color: new THREE.Color(isTail ? '#ef233c' : '#f8fafc'),
                metalness: 0.1,
                roughness: 0.12,
                clearcoat: 1.0,
                emissive: new THREE.Color(isTail ? '#ff1e2e' : '#e0f2fe'),
                emissiveIntensity: isTail ? 1.8 : 1.5,
              })
            } else {
              pbr = new THREE.MeshPhysicalMaterial({
                color: new THREE.Color(paintHex),
                metalness: 0.54,
                roughness: 0.22,
                clearcoat: 1.0,
                clearcoatRoughness: 0.06,
                envMapIntensity: 1.25,
              })
            }
            obj.geometry.computeVertexNormals()
            obj.material = pbr
            obj.castShadow = true
            obj.receiveShadow = true
            obj.userData.cadMaterial = matName
            obj.userData.partName = cleanPartName
            obj.userData.origPbr = pbr
          })
          grp.add(gltf.scene)
          finalizeAndFrame(grp)
        },
        undefined,
        () => {
          if (!disposed) loadStlFallback()
        },
      )
    } else {
      loadStlFallback()
    }

    let rafId = 0
    const animate = () => {
      if (disposed) return
      rafId = window.requestAnimationFrame(animate)
      controls.update()
      const cam = activeCameraRef.current || perspCamera
      renderer.render(scene, cam)
    }
    animate()

    const onResize = () => {
      if (!el || disposed) return
      const nw = el.clientWidth || 720
      const nh = el.clientHeight || 440
      perspCamera.aspect = nw / nh
      perspCamera.updateProjectionMatrix()
      syncOrthoFrustum(nw, nh)
      renderer.setSize(nw, nh)
    }
    window.addEventListener('resize', onResize)

    return () => {
      disposed = true
      window.cancelAnimationFrame(rafId)
      window.removeEventListener('resize', onResize)
      renderer.domElement.removeEventListener('pointerdown', onPointerDown)
      renderer.domElement.removeEventListener('pointerup', onPointerUp)
      controls.dispose()
      envTex.dispose()
      pmrem.dispose()
      renderer.dispose()
      rootGroupRef.current = null
      bboxHelperRef.current = null
      printBedRef.current = null
      measureGroupRef.current = null
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stlUrl, glbUrl, reloadKey])

  const setCameraPreset = (preset: 'hero' | 'front' | 'right' | 'left' | 'rear' | 'top') => {
    const cam = activeCameraRef.current
    if (!cam || !controlsRef.current) return
    const { dist, centerY } = modelMetricsRef.current
    setAutoRotate(false)
    if (preset === 'hero') {
      cam.position.set(dist * 0.85, dist * 0.48, dist * 0.88)
    } else if (preset === 'right') {
      cam.position.set(0, centerY + 0.01, dist * 1.18)
    } else if (preset === 'left') {
      cam.position.set(0, centerY + 0.01, -dist * 1.18)
    } else if (preset === 'front') {
      cam.position.set(dist * 1.18, centerY + 0.01, 0)
    } else if (preset === 'rear') {
      cam.position.set(-dist * 1.18, centerY + 0.01, 0)
    } else {
      cam.position.set(0, dist * 1.38, 0.01)
    }
    if (perspCameraRef.current) perspCameraRef.current.position.copy(cam.position)
    if (orthoCameraRef.current) orthoCameraRef.current.position.copy(cam.position)
    controlsRef.current.target.set(0, centerY, 0)
    controlsRef.current.update()
  }

  const handleSnapshotPng = () => {
    const renderer = rendererRef.current
    if (!renderer) return
    const dataUrl = renderer.domElement.toDataURL('image/png')
    const a = document.createElement('a')
    a.href = dataUrl
    a.download = `${(title || 'penelope_cad').replace(/[^a-zA-Z0-9_-]+/g, '_')}.png`
    a.click()
  }

  return (
    <div className="relative flex h-[475px] w-full flex-col overflow-hidden rounded-xl border border-white/10 bg-[#070b14]">
      {/* Top-Left Fusion Shading, Edges, Measure Caliper & Environment Toolbar */}
      <div className="absolute left-3 top-3 z-10 flex max-w-[calc(100%-132px)] flex-wrap items-center gap-1 rounded-lg border border-white/10 bg-[#0d1324]/92 p-1 text-[10px] backdrop-blur">
        {(['showroom', 'clay', 'xray'] as const).map((m) => (
          <button
            key={m}
            onClick={() => setShading(m)}
            className={`rounded-md px-2 py-0.5 font-semibold capitalize transition ${
              shading === m ? 'bg-sky-500 text-slate-950' : 'text-slate-300 hover:bg-white/10'
            }`}
          >
            {m === 'xray' ? 'X-Ray' : m}
          </button>
        ))}
        <span className="h-3.5 w-px bg-white/15" />
        <button
          onClick={() => setShowEdges((v) => !v)}
          title="Fusion Shaded-with-Visible-Edges (Crease Lines)"
          className={`flex items-center gap-1 rounded-md px-1.5 py-0.5 font-medium transition ${
            showEdges ? 'bg-cyan-500/85 text-slate-950 font-semibold' : 'text-slate-300 hover:bg-white/10'
          }`}
        >
          <Sparkles className="h-3 w-3" />
          Edges
        </button>
        <button
          onClick={() => setWireframe((w) => !w)}
          title="Toggle Wireframe Mesh"
          className={`flex items-center gap-1 rounded-md px-1.5 py-0.5 font-medium transition ${
            wireframe ? 'bg-indigo-500 text-white' : 'text-slate-300 hover:bg-white/10'
          }`}
        >
          <Grid className="h-3 w-3" />
          Wire
        </button>
        <button
          onClick={() => {
            setMeasureMode((v) => {
              const next = !v
              if (!next) clearMeasurementGraphics()
              else setAutoRotate(false)
              return next
            })
          }}
          title="3D Point-to-Point Caliper Measure (Click 2 points on model)"
          className={`flex items-center gap-1 rounded-md px-1.5 py-0.5 font-semibold transition ${
            measureMode
              ? 'bg-amber-400 text-slate-950 ring-1 ring-amber-300'
              : 'text-slate-300 hover:bg-white/10'
          }`}
        >
          <Ruler className="h-3 w-3" />
          Measure
        </button>
        {onTogglePickMode && (
          <button
            onClick={() => {
              if (!pickMode) {
                setMeasureMode(false)
                setAutoRotate(false)
              }
              onTogglePickMode()
            }}
            title="Click anywhere on the 3D model to attach a tow hook, tab, boss, or drill a hole non-destructively!"
            className={`flex items-center gap-1 rounded-md px-1.5 py-0.5 font-semibold transition ${
              pickMode
                ? 'bg-fuchsia-500 text-white shadow-sm shadow-fuchsia-500/40'
                : 'text-fuchsia-200 hover:bg-fuchsia-500/20'
            }`}
          >
            <Crosshair className="h-3 w-3" />
            Click-to-Edit
          </button>
        )}
        <button
          onClick={() => setShowBBox((v) => !v)}
          title="Toggle 3D Bounding Box"
          className={`flex items-center gap-1 rounded-md px-1.5 py-0.5 font-medium transition ${
            showBBox ? 'bg-cyan-500 text-slate-950' : 'text-slate-300 hover:bg-white/10'
          }`}
        >
          <Maximize className="h-3 w-3" />
          BBox
        </button>
        <button
          onClick={() => setShowPrintBed((v) => !v)}
          title="Toggle 256×256mm 3D Printer Bed Outline"
          className={`flex items-center gap-1 rounded-md px-1.5 py-0.5 font-medium transition ${
            showPrintBed ? 'bg-emerald-500 text-slate-950' : 'text-slate-300 hover:bg-white/10'
          }`}
        >
          <Printer className="h-3 w-3" />
          Bed
        </button>
        <button
          onClick={() =>
            setEnvTheme((prev) =>
              prev === 'dark' ? 'studio' : prev === 'studio' ? 'blueprint' : 'dark',
            )
          }
          title="Switch Studio Lighting Theme (Dark / Light / Blueprint)"
          className="flex items-center gap-1 rounded-md px-1.5 py-0.5 text-slate-300 hover:bg-white/10"
        >
          <Sun className="h-3 w-3 text-amber-300" />
          <span className="capitalize">{envTheme}</span>
        </button>
        <button
          onClick={() => setAutoRotate((r) => !r)}
          title="Toggle Turntable Spin"
          className={`flex items-center gap-1 rounded-md px-1.5 py-0.5 font-medium transition ${
            autoRotate ? 'bg-emerald-500/25 text-emerald-200' : 'text-slate-400 hover:bg-white/10'
          }`}
        >
          <RefreshCw className="h-3 w-3" />
          Spin
        </button>
      </div>

      {/* Top-Right Fusion 360 Interactive ViewCube + Ortho/Persp Toggle + Snapshot */}
      <div className="absolute right-3 top-3 z-10 flex flex-col items-end gap-1.5">
        <div className="flex items-center gap-1 rounded-lg border border-white/10 bg-[#0d1324]/92 p-1 text-[10px] backdrop-blur">
          <button
            onClick={() => setIsOrtho((o) => !o)}
            title="Switch Perspective / True Orthographic Engineering Camera"
            className={`rounded px-1.5 py-0.5 font-mono font-bold transition ${
              isOrtho
                ? 'bg-violet-500 text-white'
                : 'bg-white/5 text-slate-300 hover:bg-white/15 hover:text-white'
            }`}
          >
            {isOrtho ? 'ORTHO' : 'PERSP'}
          </button>
          <span className="h-3 w-px bg-white/15" />
          <button
            onClick={handleSnapshotPng}
            title="Save 3D Render Snapshot (.png)"
            className="rounded p-1 text-cyan-300 hover:bg-white/12 hover:text-white"
          >
            <Camera className="h-3.5 w-3.5" />
          </button>
          <button
            onClick={() => {
              setCameraPreset('hero')
              setAutoRotate(true)
              setSectionAxis('off')
              setExplodeFactor(0)
              clearMeasurementGraphics()
            }}
            title="Reset camera, spin, explode & section cut"
            className="rounded p-1 text-slate-300 hover:bg-white/12 hover:text-white"
          >
            <RotateCcw className="h-3 w-3" />
          </button>
        </div>

        {/* Fusion-style Interactive Orientation ViewCube */}
        <div className="grid w-[92px] grid-cols-3 gap-0.5 rounded-lg border border-cyan-400/25 bg-[#0b1120]/90 p-1 text-[8.5px] font-bold tracking-wider text-slate-300 shadow-lg backdrop-blur">
          <button
            onClick={() => setCameraPreset('hero')}
            className="rounded bg-cyan-500/20 py-1 text-cyan-200 hover:bg-cyan-500 hover:text-slate-950"
            title="Isometric 3/4 View"
          >
            ISO
          </button>
          <button
            onClick={() => setCameraPreset('top')}
            className="rounded bg-white/8 py-1 hover:bg-sky-500 hover:text-slate-950"
            title="Top View (+Z)"
          >
            TOP
          </button>
          <button
            onClick={() => setCameraPreset('rear')}
            className="rounded bg-white/8 py-1 hover:bg-sky-500 hover:text-slate-950"
            title="Rear View (-X)"
          >
            BACK
          </button>
          <button
            onClick={() => setCameraPreset('left')}
            className="rounded bg-white/8 py-1 hover:bg-sky-500 hover:text-slate-950"
            title="Left Side View"
          >
            LEFT
          </button>
          <button
            onClick={() => setCameraPreset('front')}
            className="rounded bg-sky-500/25 py-1 text-sky-200 hover:bg-sky-500 hover:text-slate-950"
            title="Front View (+X)"
          >
            FRNT
          </button>
          <button
            onClick={() => setCameraPreset('right')}
            className="rounded bg-white/8 py-1 hover:bg-sky-500 hover:text-slate-950"
            title="Right Side View"
          >
            RGHT
          </button>
        </div>
      </div>

      {/* Live 3D Caliper Measurement HUD */}
      {measureMode && (
        <div className="absolute left-3 top-14 z-10 flex items-center gap-2 rounded-lg border border-amber-400/40 bg-[#0d1324]/95 px-2.5 py-1.5 text-[10.5px] text-amber-100 shadow-lg backdrop-blur">
          <Ruler className="h-3.5 w-3.5 shrink-0 text-amber-300" />
          {measureResult ? (
            <div className="flex flex-wrap items-center gap-2 font-mono">
              <span className="font-bold text-cyan-300">
                Dist: {fmtMeasure(measureResult.distMm, units)}
              </span>
              <span className="text-slate-400">
                ΔX {fmtMeasure(measureResult.dxMm, units)} · ΔY{' '}
                {fmtMeasure(measureResult.dyMm, units)} · ΔZ {fmtMeasure(measureResult.dzMm, units)}
              </span>
              <button
                onClick={clearMeasurementGraphics}
                className="rounded bg-white/10 px-1.5 py-0.5 text-[9.5px] text-slate-200 hover:bg-white/20"
              >
                Clear
              </button>
            </div>
          ) : measurePending ? (
            <span>Point 1 locked — click second point on model to measure distance.</span>
          ) : (
            <span>Caliper active — click any two points on the 3D surface to measure.</span>
          )}
          <button
            onClick={() => {
              setMeasureMode(false)
              clearMeasurementGraphics()
            }}
            className="ml-1 rounded p-0.5 text-slate-400 hover:bg-white/10 hover:text-white"
          >
            <X className="h-3 w-3" />
          </button>
        </div>
      )}

      {/* Bottom-Left Paint Swatches + Section Cut Slicer + Exploded Assembly Slider */}
      <div className="absolute bottom-2.5 left-3 z-10 flex flex-wrap items-center gap-1.5">
        {shading === 'showroom' && (
          <div className="flex items-center gap-1.5 rounded-lg border border-white/10 bg-[#0d1324]/88 px-2 py-1 backdrop-blur">
            <span className="text-[10px] font-semibold text-slate-400">Paint:</span>
            {PAINT_SWATCHES.map((sw) => (
              <button
                key={sw.id}
                title={sw.label}
                onClick={() => setPaintHex(sw.hex)}
                className={`h-3.5 w-3.5 rounded-full border transition ${
                  paintHex === sw.hex
                    ? 'scale-110 border-white ring-2 ring-white/85'
                    : 'border-white/30 hover:scale-105'
                }`}
                style={{ backgroundColor: sw.hex }}
              />
            ))}
          </div>
        )}

        {/* Fusion-style Interactive Cross-Section Slicer */}
        <div className="flex items-center gap-1 rounded-lg border border-white/10 bg-[#0d1324]/88 px-2 py-1 text-[10px] backdrop-blur">
          <Scissors className="h-3 w-3 text-amber-300" />
          <span className="font-semibold text-slate-400">Section:</span>
          {(['off', 'x', 'y', 'z'] as const).map((ax) => (
            <button
              key={ax}
              onClick={() => setSectionAxis(ax)}
              className={`rounded px-1.5 py-0.5 font-bold uppercase transition ${
                sectionAxis === ax
                  ? 'bg-amber-400 text-slate-950'
                  : 'text-slate-300 hover:bg-white/10'
              }`}
            >
              {ax === 'off' ? 'Off' : ax === 'y' ? 'Z' : ax === 'z' ? 'Y' : 'X'}
            </button>
          ))}
          {sectionAxis !== 'off' && (
            <input
              type="range"
              min={5}
              max={95}
              value={sectionPos}
              onChange={(e) => setSectionPos(Number(e.target.value))}
              className="h-1.5 w-16 accent-amber-400"
            />
          )}
        </div>

        {/* Fusion-style Exploded Assembly View Slider */}
        <div className="flex items-center gap-1.5 rounded-lg border border-white/10 bg-[#0d1324]/88 px-2 py-1 text-[10px] backdrop-blur">
          <Layers className="h-3 w-3 text-violet-300" />
          <span className="font-semibold text-slate-400">Explode:</span>
          <input
            type="range"
            min={0}
            max={100}
            value={explodeFactor}
            onChange={(e) => setExplodeFactor(Number(e.target.value))}
            title="Explode Multi-Part Assembly View"
            className="h-1.5 w-16 accent-violet-400"
          />
          <span className="w-7 text-right font-mono text-[9.5px] text-violet-200">
            {explodeFactor}%
          </span>
        </div>
      </div>

      <div className="absolute bottom-2.5 right-3 z-10 hidden rounded-md bg-[#0d1324]/80 px-2 py-0.5 font-mono text-[10px] text-slate-400 2xl:block">
        Drag orbit · Right-drag pan · Scroll zoom
      </div>

      {loading && (
        <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center bg-[#070b14]/70 text-xs text-sky-300">
          <Box className="mr-2 h-4 w-4 animate-spin" />
          Rendering PBR 3D showroom preview...
        </div>
      )}

      {loadErr && (
        <div className="flex h-full items-center justify-center text-xs text-rose-300">
          <Eye className="mr-1.5 h-4 w-4" />
          {loadErr}
        </div>
      )}

      <div
        ref={containerRef}
        className={`h-full w-full ${
          measureMode || pickMode ? 'cursor-crosshair' : 'cursor-grab active:cursor-grabbing'
        }`}
      />
    </div>
  )
}
