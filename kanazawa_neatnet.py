# -*- coding: utf-8 -*-
"""
金沢市 道路简化 (motorway|trunk|primary|secondary) with neatnet
零偏移重建交叉口节点（由简化后线段端点直接构图）

输出:
  1) ./kanazawa_neatnet/kanazawa_raw.gpkg                 (WGS84, 原始 nodes/edges)
  2) ./kanazawa_neatnet/kanazawa_neatnet_edges_m.gpkg     (米制, 简化后线)
  3) ./kanazawa_neatnet/kanazawa_neatnet_edges.gpkg       (WGS84, 简化后线)
  4) ./kanazawa_neatnet/kanazawa_neatnet_nodes_m.gpkg     (米制, 交叉口点 + degree) ← 零偏移
  5) ./kanazawa_neatnet/kanazawa_neatnet_nodes.gpkg       (WGS84, 交叉口点 + degree)
  6) ./kanazawa_neatnet/nodes_degree_ge6.csv              (WGS84, 度数≥6 节点清单)
  7) ./kanazawa_neatnet/summary.txt                       (统计摘要)
"""

import os
import math
import pandas as pd
import geopandas as gpd
import osmnx as ox
from shapely.geometry import Point, LineString, MultiLineString
import neatnet as nn
import networkx as nx

# ---------------- 参数区（可按需调整） ---------------- #
PLACE = "金沢市, 石川県, 日本"
OUTDIR = "./kanazawa_neatnet"
CUSTOM_FILTER = '["highway"~"motorway|trunk|primary|secondary"]'

# neatnet 简化迭代次数（建议 1~2）
NEAT_LOOPS = 2

# “端点去重”的坐标四舍五入精度（米）：越小越严格，0.5~1.0m 通常足够
ROUND_PREC_M = 1.0

# 用于长度/聚合的投影坐标系（单位=米）
PROJECT_EPSG = 3857
# --------------------------------------------------- #

ox.settings.use_cache = True
ox.settings.log_console = True
ox.settings.timeout = 180
os.makedirs(OUTDIR, exist_ok=True)


# ========== 工具函数 ==========
def iter_lines(geom):
    """统一把 (Multi)LineString 迭代为单条 LineString"""
    if geom is None:
        return
    if isinstance(geom, MultiLineString):
        for g in geom.geoms:
            yield g
    elif isinstance(geom, LineString):
        yield geom


def build_nodes_from_edge_endpoints(edges_m: gpd.GeoDataFrame,
                                    round_prec_m: float = 1.0) -> gpd.GeoDataFrame:
    """
    零偏移重建节点：
    - 从每条（简化后）线段抽取起终点
    - 对端点坐标按给定精度四舍五入建立“同一节点”键（不改变原坐标，只做归并）
    - 用 NetworkX 构图，计算度数
    - 返回节点 GeoDataFrame（geometry 为原始端点坐标，不做任何平移）
    """
    # 1) 抽端点并归并 key
    def key_of(pt: Point):
        return (round(pt.x / round_prec_m) * round_prec_m,
                round(pt.y / round_prec_m) * round_prec_m)

    key_to_point = {}   # 代表点（保留首次出现的原端点坐标）
    edges_uv = []       # (key_u, key_v)

    for geom in edges_m.geometry:
        for ls in iter_lines(geom):
            coords = list(ls.coords)
            if len(coords) < 2:
                continue
            p0 = Point(coords[0]); p1 = Point(coords[-1])
            ku = key_of(p0); kv = key_of(p1)
            if ku not in key_to_point:
                key_to_point[ku] = p0
            if kv not in key_to_point:
                key_to_point[kv] = p1
            edges_uv.append((ku, kv))

    # 2) 用 key 构无向图并算度数
    G = nx.Graph()
    for ku, kv in edges_uv:
        G.add_node(ku)
        G.add_node(kv)
        if ku != kv:
            G.add_edge(ku, kv)

    deg = dict(G.degree())

    # 3) 生成节点 GDF（geometry 用“原端点”→零偏移）
    rows = []
    for k, d in deg.items():
        pt = key_to_point[k]   # 原始端点坐标
        rows.append({"degree": int(d), "geometry": pt})
    nodes_m = gpd.GeoDataFrame(rows, crs=edges_m.crs)

    return nodes_m
# =============================


def main():
    print("① 抓取 OSM 原始网络（不简化） …")
    G_raw = ox.graph_from_place(
        PLACE, network_type="drive",
        custom_filter=CUSTOM_FILTER,
        simplify=False, retain_all=True
    )
    nodes_raw, edges_raw = ox.graph_to_gdfs(G_raw)
    raw_path = os.path.join(OUTDIR, "kanazawa_raw.gpkg")
    edges_raw.to_file(raw_path, layer="edges", driver="GPKG")
    nodes_raw.to_file(raw_path, layer="nodes", driver="GPKG")
    print(f"原始: {len(nodes_raw)} nodes, {len(edges_raw)} edges → {raw_path}")

    print(f"② neatnet 简化 (n_loops={NEAT_LOOPS}) …")
    # neatnet 要求输入为米制坐标
    edges_m_in = edges_raw.to_crs(epsg=PROJECT_EPSG)
    edges_m_out = nn.neatify(edges_m_in, n_loops=NEAT_LOOPS)

    # 保存米制与回投 WGS84 的两份结果（线）
    edges_m_path = os.path.join(OUTDIR, "kanazawa_neatnet_edges_m.gpkg")
    edges_m_out.to_file(edges_m_path, driver="GPKG")
    edges_wgs = edges_m_out.to_crs(epsg=4326)
    edges_wgs_path = os.path.join(OUTDIR, "kanazawa_neatnet_edges.gpkg")
    edges_wgs.to_file(edges_wgs_path, driver="GPKG")
    print(f"简化后线(米制): {edges_m_path}")
    print(f"简化后线(WGS84): {edges_wgs_path}")

    print("③ 零偏移：由简化后线段端点重建交叉口节点并计算度数 …")
    nodes_m = build_nodes_from_edge_endpoints(edges_m_out, round_prec_m=ROUND_PREC_M)

    # 保存节点（米制 & WGS84）
    nodes_m_path = os.path.join(OUTDIR, "kanazawa_neatnet_nodes_m.gpkg")
    nodes_m.to_file(nodes_m_path, driver="GPKG")
    nodes_wgs = nodes_m.to_crs(epsg=4326)
    nodes_wgs_path = os.path.join(OUTDIR, "kanazawa_neatnet_nodes.gpkg")
    nodes_wgs.to_file(nodes_wgs_path, driver="GPKG")
    print(f"交叉口点(米制): {nodes_m_path}")
    print(f"交叉口点(WGS84): {nodes_wgs_path}")

    print("④ 导出度数≥6 节点清单 …")
    high = nodes_wgs[nodes_wgs["degree"] >= 6].copy()
    high["lon"] = high.geometry.x
    high["lat"] = high.geometry.y
    high_csv = os.path.join(OUTDIR, "nodes_degree_ge6.csv")
    high[["lon", "lat", "degree"]].to_csv(high_csv, index=False, encoding="utf-8-sig")
    print(f"CSV: {high_csv} (rows={len(high)})")

    # 简要统计
    edges_len_km = edges_m_out.length.sum() / 1000.0
    with open(os.path.join(OUTDIR, "summary.txt"), "w", encoding="utf-8") as f:
        f.write(f"PLACE: {PLACE}\n")
        f.write(f"filter: {CUSTOM_FILTER}\n")
        f.write(f"neatnet n_loops: {NEAT_LOOPS}\n")
        f.write(f"edges (raw): {len(edges_raw)}\n")
        f.write(f"edges (simplified): {len(edges_m_out)}\n")
        f.write(f"total length (km, simplified): {edges_len_km:.2f}\n")
        f.write(f"nodes (>=6 degree): {len(high)}\n")

    print("完成 ✅")


if __name__ == "__main__":
    main()
