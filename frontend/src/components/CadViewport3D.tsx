import { useEffect, useRef, useState } from 'react'
import * as THREE from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'
import { STLLoader } from 'three/examples/jsm/loaders/STLLoader.js'
import { Box, Eye, Grid, RefreshCw, RotateCcw } from 'lucide-react'

interface CadViewport3DProps {
  stlUrl: string | null
  glbUrl?: string | null
  reloadKey: string | number
}

const PAINT_SWATCHES: Array<{ id: string; label: string; hex: string }> = [
  { id: 'crimson', label: 'Crimson', hex: '#dc2626' },
  { id: 'cobalt', label: 'Cobalt', hex: '#2563eb' },
  { id: 'emerald', label: 'Emerald', hex: '#10b981' },
  { id: 'sunset', label: 'Sunset', hex: '#f97316' },
  { id: 'pearl', label: 'Pearl', hex: '#e2e8f0' },
  { id: 'gunmetal', label: 'Gunmetal', hex: '#475569' },
]

export function CadViewport3D({ stlUrl, glbUrl, reloadKey }: CadViewport3DProps) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const [wireframe, setWireframe] = useState(false)
  const [shading, setShading] = useState<'showroom' | 'clay' | 'xray'>('showroom')
  const [paintHex, setPaintHex] = useState<string>('#dc2626')
  const [autoRotate, setAutoRotate] = useState(true)
  const [loading, setLoading] = useState(false)
  const [loadErr, setLoadErr] = useState<string | null>(null)

  const rootGroupRef = useRef<THREE.Group | null>(null)
  const controlsRef = useRef<OrbitControls | null>(null)
  const cameraRef = useRef<THREE.PerspectiveCamera | null>(null)
  const modelMetricsRef = useRef<{ dist: number; centerY: number }>({ dist: 220, centerY: 20 })

  const applyShadingToGroup = (
    group: THREE.Group,
    mode: 'showroom' | 'clay' | 'xray',
    wire: boolean,
    carPaintHex: string,
  ) => {
    group.traverse((obj) => {
      if (!(obj instanceof THREE.Mesh)) return
      const tag = String(obj.userData.cadMaterial || obj.name || 'paint').toLowerCase()
      const orig = obj.userData.origPbr as THREE.MeshPhysicalMaterial | undefined

      if (mode === 'clay') {
        obj.material = new THREE.MeshStandardMaterial({
          color: '#cbd5e1',
          metalness: 0.06,
          roughness: 0.78,
          wireframe: wire,
        })
      } else if (mode === 'xray') {
        obj.material = new THREE.MeshPhysicalMaterial({
          color: '#22d3ee',
          metalness: 0.2,
          roughness: 0.2,
          transparent: true,
          opacity: 0.42,
          wireframe: wire,
        })
      } else if (orig) {
        const mat = orig.clone()
        mat.wireframe = wire
        if (tag === 'paint' || tag.startsWith('paint_')) {
          mat.color.set(carPaintHex)
          mat.clearcoat = 1.0
          mat.clearcoatRoughness = 0.07
        }
        obj.material = mat
      }
    })
  }

  useEffect(() => {
    if (rootGroupRef.current) {
      applyShadingToGroup(rootGroupRef.current, shading, wireframe, paintHex)
    }
  }, [wireframe, shading, paintHex])

  useEffect(() => {
    if (controlsRef.current) {
      controlsRef.current.autoRotate = autoRotate
    }
  }, [autoRotate])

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

    const camera = new THREE.PerspectiveCamera(38, width / height, 0.5, 4000)
    camera.position.set(160, 100, 160)
    cameraRef.current = camera

    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false })
    renderer.setSize(width, height)
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
    renderer.shadowMap.enabled = true
    renderer.shadowMap.type = THREE.PCFSoftShadowMap
    renderer.toneMapping = THREE.ACESFilmicToneMapping
    renderer.toneMappingExposure = 1.15
    el.innerHTML = ''
    el.appendChild(renderer.domElement)

    // Studio procedural showroom reflections via PMREMGenerator + RoomEnvironment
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

    // 3-point automotive showroom lighting + soft key shadow
    const hemi = new THREE.HemisphereLight('#e0f2fe', '#0f172a', 0.85)
    scene.add(hemi)

    const keyLight = new THREE.DirectionalLight('#ffffff', 2.0)
    keyLight.position.set(150, 240, 160)
    keyLight.castShadow = true
    keyLight.shadow.mapSize.set(1024, 1024)
    keyLight.shadow.camera.near = 20
    keyLight.shadow.camera.far = 700
    const sBound = 160
    keyLight.shadow.camera.left = -sBound
    keyLight.shadow.camera.right = sBound
    keyLight.shadow.camera.top = sBound
    keyLight.shadow.camera.bottom = -sBound
    keyLight.shadow.bias = -0.0005
    scene.add(keyLight)

    const rimLight = new THREE.DirectionalLight('#38bdf8', 0.95)
    rimLight.position.set(-160, 110, -140)
    scene.add(rimLight)

    // Shadow-catching showroom floor + subtle millimeter CAD grid
    const floorGeo = new THREE.CircleGeometry(360, 64)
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

    const grid = new THREE.GridHelper(260, 26, '#38bdf8', '#17233a')
    grid.position.y = -0.05
    scene.add(grid)

    const finalizeAndFrame = (group: THREE.Group) => {
      if (disposed) return
      // Penelope CAD uses Z-up; Three.js uses Y-up -> rotate -90 deg around X
      group.rotation.x = -Math.PI / 2
      group.updateMatrixWorld(true)

      const box = new THREE.Box3().setFromObject(group)
      const center = new THREE.Vector3()
      const size = new THREE.Vector3()
      box.getCenter(center)
      box.getSize(size)
      group.position.set(-center.x, -box.min.y, -center.z)
      group.updateMatrixWorld(true)

      scene.add(group)
      rootGroupRef.current = group
      applyShadingToGroup(group, shading, wireframe, paintHex)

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
            const rawTag = [
              srcMat?.name || '',
              obj.name || '',
              obj.parent?.name || '',
            ]
              .join(' ')
              .toLowerCase()

            let matName = 'paint'
            if (rawTag.includes('rubber') || rawTag.includes('tire')) matName = 'rubber'
            else if (rawTag.includes('alloy') || rawTag.includes('rim')) matName = 'alloy'
            else if (rawTag.includes('chrome')) matName = 'chrome'
            else if (rawTag.includes('glass') || rawTag.includes('greenhouse')) matName = 'glass'
            else if (rawTag.includes('carbon') || rawTag.includes('axle') || rawTag.includes('spoiler')) matName = 'carbon'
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
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stlUrl, glbUrl, reloadKey])

  const setCameraPreset = (preset: 'hero' | 'side' | 'front' | 'top') => {
    if (!cameraRef.current || !controlsRef.current) return
    const { dist, centerY } = modelMetricsRef.current
    setAutoRotate(false)
    if (preset === 'hero') {
      cameraRef.current.position.set(dist * 0.85, dist * 0.48, dist * 0.88)
    } else if (preset === 'side') {
      cameraRef.current.position.set(0, centerY + dist * 0.14, dist * 1.15)
    } else if (preset === 'front') {
      cameraRef.current.position.set(dist * 1.15, centerY + dist * 0.16, 0)
    } else {
      cameraRef.current.position.set(0, dist * 1.35, 0.01)
    }
    controlsRef.current.target.set(0, centerY, 0)
    controlsRef.current.update()
  }

  return (
    <div className="relative flex h-[440px] w-full flex-col overflow-hidden rounded-xl border border-white/10 bg-[#070b14]">
      {/* Top-Left Shading & Mesh Controls */}
      <div className="absolute left-3 top-3 z-10 flex flex-wrap items-center gap-1.5 rounded-lg border border-white/10 bg-[#0d1324]/90 p-1 text-[10.5px] backdrop-blur">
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
          className={`flex items-center gap-1 rounded-md px-2 py-0.5 font-medium transition ${
            wireframe ? 'bg-indigo-500 text-white' : 'text-slate-300 hover:bg-white/10'
          }`}
        >
          <Grid className="h-3 w-3" />
          Wireframe
        </button>
        <button
          onClick={() => setAutoRotate((r) => !r)}
          className={`flex items-center gap-1 rounded-md px-2 py-0.5 font-medium transition ${
            autoRotate ? 'bg-emerald-500/25 text-emerald-200' : 'text-slate-400 hover:bg-white/10'
          }`}
        >
          <RefreshCw className="h-3 w-3" />
          Spin
        </button>
      </div>

      {/* Top-Right Camera Angle Presets */}
      <div className="absolute right-3 top-3 z-10 flex items-center gap-1 rounded-lg border border-white/10 bg-[#0d1324]/90 p-1 text-[10px] backdrop-blur">
        {(
          [
            { id: 'hero', label: '3/4 Hero' },
            { id: 'side', label: 'Side' },
            { id: 'front', label: 'Front' },
            { id: 'top', label: 'Top' },
          ] as const
        ).map((cam) => (
          <button
            key={cam.id}
            onClick={() => setCameraPreset(cam.id)}
            className="rounded px-2 py-0.5 font-medium text-slate-300 transition hover:bg-white/12 hover:text-white"
          >
            {cam.label}
          </button>
        ))}
        <button
          onClick={() => {
            setCameraPreset('hero')
            setAutoRotate(true)
          }}
          title="Reset camera & spin"
          className="rounded p-1 text-slate-300 hover:bg-white/12 hover:text-white"
        >
          <RotateCcw className="h-3 w-3" />
        </button>
      </div>

      {/* Bottom-Left Paint Color Swatches */}
      {shading === 'showroom' && (
        <div className="absolute bottom-2.5 left-3 z-10 flex items-center gap-1.5 rounded-lg border border-white/10 bg-[#0d1324]/85 px-2 py-1 backdrop-blur">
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

      <div className="absolute bottom-2.5 right-3 z-10 rounded-md bg-[#0d1324]/80 px-2 py-0.5 font-mono text-[10px] text-slate-400">
        Drag to orbit · Right-drag to pan · Scroll to zoom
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
