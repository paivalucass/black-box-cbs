import type { Device, Link } from './types'

export const NODE_WIDTH = 144
export const NODE_HEIGHT = 54
const COLUMN_GAP = NODE_WIDTH + 32
const ROW_GAP = 136

type Point = { x: number; y: number }
type Graph = Map<string, string[]>
type Layout = Map<string, Point>

function adjacency(ids: string[], links: Link[]): Graph {
    const graph = new Map(ids.map(id => [id, [] as string[]]))
    for (const { a, b } of links) {
        if (!graph.has(a.node) || !graph.has(b.node) || a.node === b.node) continue
        if (!graph.get(a.node)!.includes(b.node)) {
            graph.get(a.node)!.push(b.node)
            graph.get(b.node)!.push(a.node)
        }
    }
    for (const neighbors of graph.values()) neighbors.sort()
    return graph
}

function components(graph: Graph): string[][] {
    const seen = new Set<string>()
    const result: string[][] = []
    for (const id of graph.keys()) {
        if (seen.has(id)) continue
        const group = [id]
        seen.add(id)
        for (const node of group) {
            for (const neighbor of graph.get(node)!) {
                if (!seen.has(neighbor)) {
                    seen.add(neighbor)
                    group.push(neighbor)
                }
            }
        }
        result.push(group)
    }
    return result
}

function distances(graph: Graph, root: string): Map<string, number> {
    const result = new Map([[root, 0]])
    const pending = [root]
    for (const node of pending) {
        for (const neighbor of graph.get(node)!) {
            if (!result.has(neighbor)) {
                result.set(neighbor, result.get(node)! + 1)
                pending.push(neighbor)
            }
        }
    }
    return result
}

function pathOrder(graph: Graph, start: string): string[] {
    const order = [start]
    const seen = new Set(order)
    for (const node of order) {
        const next = graph.get(node)!.find(neighbor => !seen.has(neighbor))
        if (next !== undefined) {
            seen.add(next)
            order.push(next)
        }
    }
    return order
}

// A ladder has two parallel paths connected by a rung at every column.
// Distances from the two switches on an end rung identify each rail and column.
function ladderColumns(graph: Graph): [string, string][] | undefined {
    const corners = [...graph.keys()].filter(id => graph.get(id)!.length === 2)
    if (graph.size < 6 || graph.size % 2 || corners.length !== 4 ||
        [...graph.values()].some(neighbors => neighbors.length < 2 || neighbors.length > 3)) return
    const first = corners[0]
    const second = graph.get(first)!.find(id => corners.includes(id))
    if (second === undefined) return
    const a = distances(graph, first)
    const b = distances(graph, second)
    const columns = Array.from({ length: graph.size / 2 }, () => [] as string[])
    for (const id of graph.keys()) {
        const da = a.get(id)!
        const db = b.get(id)!
        const column = columns[Math.min(da, db)]
        if (!column || Math.abs(da - db) !== 1) return
        column[da < db ? 0 : 1] = id
    }
    for (let i = 0; i < columns.length; i++) {
        const [top, bottom] = columns[i]
        if (top === undefined || bottom === undefined) return
        for (const [rail, id] of [top, bottom].entries()) {
            const expected = [columns[i][1 - rail], columns[i - 1]?.[rail], columns[i + 1]?.[rail]].filter(id => id !== undefined)
            if (graph.get(id)!.length !== expected.length || expected.some(peer => !graph.get(id)!.includes(peer))) return
        }
    }
    return columns as [string, string][]
}

function fabricRows(graph: Graph): [string[], string[]] | undefined {
    const levels = distances(graph, [...graph.keys()][0])
    const rows: [string[], string[]] = [[], []]
    for (const [id, depth] of levels) rows[depth % 2].push(id)
    if (rows[0].length < 2 || rows[1].length < 2) return
    for (const [index, row] of rows.entries()) {
        const opposite = new Set(rows[1 - index])
        if (row.some(id => graph.get(id)!.length !== opposite.size ||
            graph.get(id)!.some(peer => !opposite.has(peer)))) return
    }
    return rows[0].length <= rows[1].length ? rows : [rows[1], rows[0]]
}

function placeRow(layout: Layout, ids: string[], x: number, y: number) {
    ids.forEach((id, index) => {
        layout.set(id, { x: x + (index - (ids.length - 1) / 2) * COLUMN_GAP, y })
    })
}

function chainLayout(order: string[], hosts: Graph): Layout {
    const layout: Layout = new Map()
    const width = Math.max(220, ...order.map(id => Math.ceil(hosts.get(id)!.length / 2) * COLUMN_GAP + 32))
    order.forEach((id, index) => {
        const x = index * width
        layout.set(id, { x, y: 0 })
        const endpoints = hosts.get(id)!
        const split = Math.ceil(endpoints.length / 2)
        placeRow(layout, endpoints.slice(0, split), x, -ROW_GAP)
        placeRow(layout, endpoints.slice(split), x, ROW_GAP)
    })
    return layout
}

function ladderLayout(columns: [string, string][], hosts: Graph): Layout {
    const layout: Layout = new Map()
    const width = Math.max(220, ...columns.flat().map(id => hosts.get(id)!.length * COLUMN_GAP + 32))
    columns.forEach(([top, bottom], index) => {
        const x = index * width
        layout.set(top, { x, y: 0 })
        layout.set(bottom, { x, y: ROW_GAP })
        placeRow(layout, hosts.get(top)!, x, -ROW_GAP)
        placeRow(layout, hosts.get(bottom)!, x, 2 * ROW_GAP)
    })
    return layout
}

function fabricLayout(rows: [string[], string[]], hosts: Graph): Layout {
    const layout: Layout = new Map()
    rows.forEach((row, index) => {
        const width = Math.max(220, ...row.map(id => Math.ceil(Math.sqrt(hosts.get(id)!.length)) * COLUMN_GAP + 32))
        const y = index * ROW_GAP * 2
        row.forEach((id, column) => {
            const x = (column - (row.length - 1) / 2) * width
            layout.set(id, { x, y })
            const endpoints = hosts.get(id)!
            const perRow = Math.ceil(Math.sqrt(endpoints.length))
            for (let start = 0; start < endpoints.length; start += perRow) {
                const offset = ROW_GAP + Math.floor(start / perRow) * (NODE_HEIGHT + 30)
                placeRow(layout, endpoints.slice(start, start + perRow), x, y + (index === 0 ? -offset : offset))
            }
        })
    })
    return layout
}

function radialLayout(order: string[], hosts: Graph, hub?: string): Layout {
    const layout: Layout = new Map()
    const sector = 2 * Math.PI / order.length
    const maxHosts = Math.max(1, ...order.map(id => hosts.get(id)!.length))
    const radius = Math.max(
        hub ? Math.max(250, order.length * COLUMN_GAP / (2 * Math.PI * 0.55)) : 180,
        order.length * maxHosts * COLUMN_GAP / (2 * Math.PI),
    )
    const polar = (angle: number, r: number) => ({ x: Math.cos(angle) * r, y: Math.sin(angle) * r })
    order.forEach((id, index) => {
        const angle = index * sector - Math.PI / 2
        layout.set(id, polar(angle, radius))
        const endpoints = hosts.get(id)!
        endpoints.forEach((host, i) => {
            const offset = ((i + 0.5) / endpoints.length - 0.5) * sector * 0.85
            layout.set(host, polar(angle + offset, radius + COLUMN_GAP))
        })
    })
    if (hub !== undefined) {
        layout.set(hub, { x: 0, y: 0 })
        const endpoints = hosts.get(hub)!
        endpoints.forEach((host, i) => {
            const gap = Math.floor(i * order.length / endpoints.length)
            layout.set(host, polar((gap + 0.5) * sector - Math.PI / 2, radius * 0.55))
        })
    }
    return layout
}

// Lay out a rooted tree in levels. For other connected graphs, the breadth-first
// tree supplies positions while all original links remain visible.
function layeredLayout(graph: Graph, root: string): Layout {
    const children = new Map([...graph.keys()].map(id => [id, [] as string[]]))
    const pending = [root]
    const seen = new Set(pending)
    for (const id of pending) {
        for (const peer of graph.get(id)!) {
            if (seen.has(peer)) continue
            seen.add(peer)
            pending.push(peer)
            children.get(id)!.push(peer)
        }
    }
    const layout: Layout = new Map()
    let nextX = 0
    function place(id: string, depth: number): number {
        const branches = children.get(id)!
        const positions = branches.map(child => place(child, depth + 1))
        const x = positions.length ? (positions[0] + positions[positions.length - 1]) / 2 : nextX
        if (!positions.length) nextX += COLUMN_GAP
        layout.set(id, { x, y: depth * ROW_GAP })
        return x
    }
    place(root, 0)
    return layout
}

function componentLayout(ids: string[], graph: Graph, switches: Set<string>, links: Link[]): Layout {
    const backbone = adjacency(ids.filter(id => switches.has(id)), links)
    if (backbone.size && components(backbone).length === 1) {
        const hosts = new Map([...backbone.keys()].map(id => [id, graph.get(id)!.filter(peer => !switches.has(peer))]))
        const degree = [...backbone.values()].map(neighbors => neighbors.length)
        const leaves = [...backbone.keys()].filter(id => backbone.get(id)!.length === 1)
        // Connected Ethernet end devices have one port. Check that the
        // component really consists of the backbone and direct attachments.
        if (ids.length === backbone.size + [...hosts.values()].flat().length &&
            ids.every(id => switches.has(id) || graph.get(id)!.length === 1)) {
            if (backbone.size === 1 || (leaves.length === 2 && degree.every(n => n <= 2))) {
                return chainLayout(pathOrder(backbone, leaves[0] ?? [...backbone.keys()][0]), hosts)
            }
            if (degree.every(n => n === 2)) return radialLayout(pathOrder(backbone, [...backbone.keys()][0]), hosts)
            const hub = [...backbone.keys()].find(id => backbone.get(id)!.length === backbone.size - 1)
            if (hub !== undefined && leaves.length === backbone.size - 1 && hosts.get(hub)!.length <= leaves.length) {
                return radialLayout(backbone.get(hub)!, hosts, hub)
            }
            const ladder = ladderColumns(backbone)
            if (ladder) return ladderLayout(ladder, hosts)
            const fabric = fabricRows(backbone)
            if (fabric) return fabricLayout(fabric, hosts)
        }
    }
    // Choose the most central switch, so star and tree topologies branch from
    // their hub rather than an arbitrary endpoint.
    const candidates = backbone.size ? [...backbone.keys()] : ids
    const localGraph = new Map(ids.map(id => [id, graph.get(id)!]))
    const root = candidates.map(id => ({
        id,
        depth: Math.max(...distances(localGraph, id).values()),
        degree: graph.get(id)!.length,
    })).sort((a, b) => a.depth - b.depth || b.degree - a.degree || a.id.localeCompare(b.id))[0].id
    return layeredLayout(localGraph, root)
}

export function topologyLayout(nodes: Device[], links: Link[]): Layout {
    const ids = nodes.map(node => node.id).sort()
    const graph = adjacency(ids, links)
    const switches = new Set(nodes.filter(node => node.kind === 'switch').map(node => node.id))
    const result: Layout = new Map()
    let nextY = 0
    for (const group of components(graph)) {
        const layout = componentLayout(group, graph, switches, links)
        const points = [...layout.values()]
        const minX = Math.min(...points.map(p => p.x))
        const minY = Math.min(...points.map(p => p.y))
        for (const [id, point] of layout) result.set(id, { x: point.x - minX, y: point.y - minY + nextY })
        nextY += Math.max(...points.map(p => p.y)) - minY + NODE_HEIGHT + ROW_GAP
    }
    return result
}
