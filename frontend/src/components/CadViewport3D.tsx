import { useEffect, useRef, useState } from 'react'
import * as THREE from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'
import { STLLoader } from 'three/examples/jsm/loaders/STLLoader.js'
import {
  Box,
  Camera,
  Eye,
  Grid,
  Maximize,
  Printer,
  RefreshCw,
  RotateCcw,
  Scissors,
  Sun,
} from 'lucide-react'

interface CadViewport3DProps {
  stlUrl: string | null
  glbUrl?: string | null
  reloadKey: string | number
  title?: string
}

const PAINT_SWATCHES: Array<{ id: string; label: string; hex: string }> = [
  { id: 'crimson', label: 'Crimson', hex: '#dc2626' },
  { id: 'cobalt', label: 'Cobalt', hex: '#2563eb' },
  { id: 'emerald', label: 'Emerald', hex: '#10b981' },
  { id: 'sunset', label: 'Sunset', hex: '#f97316' },
  { id: 'pearl', label: 'Pearl', hex: '#e2e8f0' },
  { id: 'gunmetal', label: 'Gunmetal', hex: '#475569' },
]

export function CadViewport3D({ stlUrl, glbUrl, reloadKey, title }: CadViewport3DProps) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const [wireframe, setWireframe] = useState(false)
  const [shading, setShading] = useState<'showroom' | 'clay' | 'xray'>('showroom')
  const [envTheme, setEnvTheme] = useState<'dark' | 'studio' | 'blueprint'>('dark')
  const [paintHex, setPaintHex] = useState<string>('#dc2626')
  const [autoRotate, setAutoRotate] = useState(true)
  const [showBBox, setShowBBox] = useState(false)
  const [showPrintBed, setShowPrintBed] = useState(false)
  const [sectionAxis, setSectionAxis] = useState<'off' | 'x' | 'y' | 'z'>('off')
  const [sectionPos, setSectionPos] = useState<number>(50) // 0..100%

  const [loading, setLoading] = useState(false)
  const [loadErr, setLoadErr] = useState<string | null>(null)

  const rootGroupRef = useRef<THREE.Group | null>(null)
  const controlsRef = useRef<OrbitControls | null>(null)
  const cameraRef = useRef<THREE.PerspectiveCamera | null>(null)
  const rendererRef = useRef<THREE.WebGLRenderer | null>(null)
  const sceneRef = useRef<THREE.Scene | null>(null)
  const floorRef = useRef<THREE.Mesh | null>(null)
  const bboxHelperRef = useRef<THREE.Box3Helper | null>(null)
  const printBedRef = useRef<THREE.LineLoop | null>(null)
  const clipPlaneRef = useRef<THREE.Plane>(new THREE.Plane(new THREE.Vector3(-1, 0, 0), 999))
  const modelBoundsRef = useRef<THREE.Box3>(new THREE.Box3())
  const modelMetricsRef = useRef<{ dist: number; centerY: number }>({ dist: 220, centerY: 20 })

  const applyShadingToGroup = (
    group: THREE.Group,
    mode: 'showroom' | 'clay' | 'xray',
    wire: boolean,
    carPaintHex: string,
    activeClipPlanes: THREE.Plane[],
  ) => {
    group.traverse((obj) => {
      if (!(obj instanceof THREE.Mesh)) return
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

  // Update live clipping plane, shading, wireframe, paint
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
        // Three.js Y is CAD Z (vertical height!)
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
      applyShadingToGroup(rootGroupRef.current, shading, wireframe, paintHex, planes)
    }
  }, [wireframe, shading, paintHex, sectionAxis, sectionPos])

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
    if (controlsRef.current) controlsRef.current.autoRotate = autoRotate
  }, [autoRotate])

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

    const width = el.clientWidth || 720
    const height = el.clientHeight || 440

    const scene = new THREE.Scene()
    scene.background = new THREE.Color('#070b14')
    scene.fog = new THREE.Fog('#070b14', 420, 1400)
    sceneRef.current = scene

    const camera = new THREE.PerspectiveCamera(38, width / height, 0.5, 4000)
    camera.position.set(160, 100, 160)
    cameraRef.current = camera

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

    const controls = new OrbitControls(camera, renderer.domElement)
    controls.enableDamping = true
    controls.dampingFactor = 0.08
    controls.autoRotate = autoRotate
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

    // 256x256mm Standard 3D Printer Build Plate Outline (Bambu / Prusa / Ender reference)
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

      const bbHelper = new THREE.Box3Helper(groundedBox, new THREE.Color('#38bdf8'))
      bbHelper.visible = showBBox
      scene.add(bbHelper)
      bboxHelperRef.current = bbHelper

      scene.add(group)
      rootGroupRef.current = group
      applyShadingToGroup(group, shading, wireframe, paintHex, [])

      const maxDim = Math.max(size.x, size.y, size.z, 30)
      const dist = maxDim * 1.75
      const centerY = size.y * 0.42
      modelMetricsRef.current = { dist, centerY }

      camera.position.set(dist * 0.85, dist * 0.48, dist * 0.88)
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
          gltf.scene.traverse((obj) => {
            if (!(obj instanceof THREE.Mesh)) return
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
      renderer.render(scene, camera)
    }
    animate()

    const onResize = () => {
      if (!el || disposed) return
      const nw = el.clientWidth || 720
      const nh = el.clientHeight || 440
      camera.aspect = nw / nh
      camera.updateProjectionMatrix()
      renderer.setSize(nw, nh)
    }
    window.addEventListener('resize', onResize)

    return () => {
      disposed = true
      window.cancelAnimationFrame(rafId)
      window.removeEventListener('resize', onResize)
      controls.dispose()
      envTex.dispose()
      pmrem.dispose()
      renderer.dispose()
      rootGroupRef.current = null
      bboxHelperRef.current = null
      printBedRef.current = null
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stlUrl, glbUrl, reloadKey])

  const setCameraPreset = (preset: 'hero' | 'front' | 'side' | 'rear' | 'top' | 'bottom') => {
    if (!cameraRef.current || !controlsRef.current) return
    const { dist, centerY } = modelMetricsRef.current
    setAutoRotate(false)
    if (preset === 'hero') {
      cameraRef.current.position.set(dist * 0.85, dist * 0.48, dist * 0.88)
    } else if (preset === 'side') {
      cameraRef.current.position.set(0, centerY + dist * 0.12, dist * 1.15)
    } else if (preset === 'front') {
      cameraRef.current.position.set(dist * 1.15, centerY + dist * 0.14, 0)
    } else if (preset === 'rear') {
      cameraRef.current.position.set(-dist * 1.15, centerY + dist * 0.16, 0)
    } else if (preset === 'top') {
      cameraRef.current.position.set(0, dist * 1.35, 0.01)
    } else {
      cameraRef.current.position.set(dist * 0.6, centerY + 12, -dist * 0.9)
    }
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
    <div className="relative flex h-[455px] w-full flex-col overflow-hidden rounded-xl border border-white/10 bg-[#070b14]">
      {/* Top-Left Shading, Inspection & Environment Toolbar */}
      <div className="absolute left-3 top-3 z-10 flex flex-wrap items-center gap-1 rounded-lg border border-white/10 bg-[#0d1324]/92 p-1 text-[10px] backdrop-blur">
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

      {/* Top-Right Camera Angle Presets + Snapshot */}
      <div className="absolute right-3 top-3 z-10 flex items-center gap-1 rounded-lg border border-white/10 bg-[#0d1324]/92 p-1 text-[10px] backdrop-blur">
        {(
          [
            { id: 'hero', label: '3/4' },
            { id: 'front', label: 'Front' },
            { id: 'side', label: 'Side' },
            { id: 'rear', label: 'Rear' },
            { id: 'top', label: 'Top' },
          ] as const
        ).map((cam) => (
          <button
            key={cam.id}
            onClick={() => setCameraPreset(cam.id)}
            className="rounded px-1.5 py-0.5 font-medium text-slate-300 transition hover:bg-white/12 hover:text-white"
          >
            {cam.label}
          </button>
        ))}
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
          }}
          title="Reset camera, spin & section cut"
          className="rounded p-1 text-slate-300 hover:bg-white/12 hover:text-white"
        >
          <RotateCcw className="h-3 w-3" />
        </button>
      </div>

      {/* Bottom-Left Paint Swatches + Live Section Cut Slicer */}
      <div className="absolute bottom-2.5 left-3 z-10 flex flex-wrap items-center gap-2">
        {shading === 'showroom' && (
          <div className="flex items-center gap-1.5 rounded-lg border border-white/10 bg-[#0d1324]/88 px-2 py-1 backdrop-blur">
            <span className="text-[10px] font-semibold text-slate-400">Paint:</span>
            {PAINT_SWATCHES.map((sw) => (
              <button
                key={sw.id}
                title={sw.label}
                onClick={() => setPaintHex(sw.hex)}
                className={`h-4 w-4 rounded-full border transition ${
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
        <div className="flex items-center gap-1.5 rounded-lg border border-white/10 bg-[#0d1324]/88 px-2 py-1 text-[10px] backdrop-blur">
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
              className="h-1.5 w-20 accent-amber-400"
            />
          )}
        </div>
      </div>

      <div className="absolute bottom-2.5 right-3 z-10 hidden rounded-md bg-[#0d1324]/80 px-2 py-0.5 font-mono text-[10px] text-slate-400 xl:block">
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

      <div ref={containerRef} className="h-full w-full cursor-grab active:cursor-grabbing" />
    </div>
  )
}
