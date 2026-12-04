# PackForge Universal Blueprint
## One design-to-factory OS for every manufactured object

### The generalized law
Manufacturability is deterministic. AI designs appearance, variants and ergonomics
inside kernels that guarantee the output can be made.

### Spine (unchanged from packaging MVP)
Brief -> AI Directions -> DOMAIN KERNEL (deterministic) -> Solvers -> Compliance
-> Cost -> Factory Match -> RFQ -> Production. Everything is a projection of the
canonical versioned DesignDocument.

### The six geometry kernels - everything manufactured is one of these
| Kernel | Represents | Outputs | Status |
|---|---|---|---|
| K1 Sheet-Fold | cartons, mailers, pouches, sleeves, labels | SVG/DXF/CF2/PDF-X4 | SHIPPED (packages/dielines) |
| K2 Solid-Parametric | bottles, jars, closures, enclosures | STL/STEP + mold specs | WAVE 1 (packages/solid) |
| K3 Pattern-Nesting | garments, bags, footwear uppers | DXF-HPGL, tech packs | WAVE 2 |
| K4 Flat-Vector | labels, signage, POP, stationery, books | PDF-X/EPS | PARTIAL (2D editor) |
| K5 Mesh-Additive | 3D-printed products, jewelry masters | STL/3MF/G-code | WAVE 3 |
| K6 Toolpath-Subtractive | furniture, wood, metal, molds | G-code/CAM | WAVE 4 |

### Category x niche matrix (kernel / process / compliance)
- Packaging: cartons, mailers, rigid, pouches, labels -> K1/K4, converters, LM+FSSAI+EPR (SHIPPED)
- Primary containers: perfume bottles, droppers, jars, tubes, pumps -> K2, glass/mold shops, Drugs+Cosmetics, food-contact (WAVE 1)
- Apparel: tees, kurtas, dresses, uniforms -> K3, garment units, Textile Labelling (WAVE 2)
- Accessories: bags, wallets, belts, caps -> K3, leather/PGU clusters (WAVE 2)
- Footwear: sneakers, sandals -> K3+K2, Agra/Chennai clusters, BIS QCO (WAVE 2)
- Jewelry: rings, pendants, hallmark pieces -> K5+K2, casters/karigars, BIS Hallmark (WAVE 3)
- Beauty: lipstick bullets, compacts, palettes -> K2+K1, molders+converters, CDSCO+LM (WAVE 1/2)
- Home: candles, planters, cookware -> K2/K6/K3, mixed, BIS + food-contact (WAVE 2/4)
- Furniture: chairs, shelves, modular -> K6, CNC/carpentry, BIS QCO (WAVE 4)
- Electronics: enclosures, housings -> K2+K4, EMS Noida/Chennai, BIS CRS + E-waste (WAVE 1/2)
- Toys: figures, board games, plush -> K5+K1/K3, mixed, IS 9873 + BIS QCO (WAVE 3)
- Stationery/print: notebooks, planners, art prints -> K4, presses, light (WAVE 2 - fastest add)
- Food/beverage: sauces, snacks, RTD -> K1+K2, co-packers, FSSAI (SHIPPED+W1)
- Wellness: supplements, ayurveda -> K1+K2, FSSAI+AYUSH (SHIPPED+W1)
- Pet: treats, toys, bowls -> K1/K5/K3, FSSAI pet feed (WAVE 2/3)
- Ceramics: mugs, plates, vases -> K2, Khurja kilns, food-contact lead/cadmium (WAVE 1/2)
- Industrial: foam inserts, pallets, crates -> K1/K6, ISTA transit (WAVE 4)
- Events/retail: signage, standees, exhibition kits -> K4, large-format (WAVE 2)
- Sporting: mats, bottles, grips -> K2/K3, BIS where QCOd (WAVE 2/3)

### Wave plan (adjacency-ordered; each wave reuses the last)
WAVE 1 - Primary containers (K2). Parametric vessel grammar (neck finish, shoulder,
body profile, base, wall), volume solver, moldability checker (draft, undercut,
sink, neck standards, stability), STL output, mold-route mapping. Same buyers,
same brands, factory graph extends to glass/mold shops. STATUS: kernel shipped
(packages/solid, tested).
WAVE 2 - K4 completion + K3 patterns. Labels/signage/books nearly free (2D editor
exists). Apparel tech packs: graded pattern blocks, seam specs, BOM, nesting
utilization.
WAVE 3 - K5 additive. Printability solver (wall thickness, overhangs), jewelry
masters, bureau + caster network.
WAVE 4 - K6 subtractive. CAM-lite: operations, fixturing, material yield.

### Universal compliance
Same evaluator, new versioned rule packs: BIS/QCO, Drugs and Cosmetics, Textile
Labelling, BIS Hallmark, IS 9873 toys, E-waste, food-contact migration. Human
approval gate and immutable audit trail hold universally (Law #3).

### Universal factory graph
Same Factory entity; new capability axes (process, tolerance, certification).
Matching engine unchanged. Cluster geography (Agra, Khurja, Surat, NCR, Rajkot)
becomes the supply moat.

### Pitch framing
Seed deck stays packaging-only for traction. Vision slide shows the 6-kernel
diagram as the ceiling; packaging is the proof. Focused wedge, platform ceiling.
