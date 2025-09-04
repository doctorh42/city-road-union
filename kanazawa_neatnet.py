# -*- coding: utf-8 -*-
"""
金沢市 道路简化（motorway/trunk/primary/secondary）→ neatnet
输出：
1) kanazawa_raw.gpkg （原始 nodes / edges）
2) kanazawa_neatnet_edges.gpkg （简化后的道路线）
3) kanazawa_neatnet_nodes.gpkg （由简化后的道路端点聚合得到的交叉口点 + 度数）
4) nodes_degree.csv （节点坐标与度数清单）
"""

import os
import math
import osmnx as ox
import geopandas as gpd
from shapely.geometry import Point
from shapely.ops import unary_union
import pandas as pd
import neatnet as nn

# ============ 参数 ============
PLACE = "金沢市, 石川県, 日本"
OUTDIR = "./kanazawa_neatnet"
CF = '["highway"~"motorway|trunk|primary|secondary"]'
NEAT_ITER = 2              # neatnet 简化迭代次数（1~2 常用）
NODE_SNAP_TOL_M = 12       # 节点聚合公差（米）；根据城市尺度可调 8~20
PROJECT_EPSG = 3857        # 用米制投影计算长度/缓冲
os.makedirs(OUTDIR, exist_ok=True)

ox.settings.use_cache = True
ox.settings.log_console = True
ox.settings.timeout = 180

def endpoints_gdf(lines_gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """从线要素抽取起点/终点（投影坐标系下）"""
    pts = []
    for idx, geom in lines_gdf.geometry.items():
        if geom is None:
            continue
        # MultiLineString 逐段处理
        for seg in (geom.geoms if geom.geom_type == "MultiLineString" else [geom]):
            coords = list(seg.coords)
            if len(coords) >= 2:
                pts.append(Point(coords[0]))
                pts.append(Point(coords[-1]))
    g = gpd.GeoDataFrame(geometry=pts, crs=lines_gdf.crs)
    return g

def snap_cluster(points: gpd.GeoDataFrame, tol: float) -> gpd.GeoDataFrame:
    """
    以 tol 为尺度对点聚合（网格量化 + dissolve）。
    非严谨拓扑聚合，但对道路节点统计足够稳定、速度快。
    """
    def _quantize(x):
        return tol * round(x / tol)

    df = points.copy()
    df["qx"] = df.geometry.x.map(_quantize)
    df["qy"] = df.geometry.y.map(_quantize)
    # 每个网格中心点作为聚合代表
    df["cell"] = df["qx"].astype(str) + "_" + df["qy"].astype(str)
    grouped = df.groupby("cell")
    centers = []
    counts = []
    for cell, sub in grouped:
        # 用几何中心（或直接用网格中心）
        cx, cy = sub["qx"].iloc[0], sub["qy"].iloc[0]
        centers.append(Point(cx, cy))
        counts.append(len(sub))
    nodes = gpd.GeoDataFrame({"count_endpoints": counts}, geometry=centers, crs=df.crs)
    return nodes

def build_nodes_degree(edges_m: gpd.GeoDataFrame, tol_m: float) -> gpd.GeoDataFrame:
    """由线端点 → 聚合 → 统计度数"""
    endpoints = endpoints_gdf(edges_m)
    nodes = snap_cluster(endpoints, tol=tol_m)
    # 节点“度数”≈端点命中次数（同一条边贡献2次）
    # 对于普通交叉口，这个值与拓扑度数一致；对极短边或自环需留意
    nodes = nodes.rename(columns={"count_endpoints": "degree"})
    return nodes

def main():
    # ① 抓取 OSM 原始网络（不简化）
    print("① 下载 OSM 数据 …")
    G_raw = ox.graph_from_place(
        PLACE, network_type="drive", custom_filter=CF,
        simplify=False, retain_all=True
    )
    nodes_raw, edges_raw = ox.graph_to_gdfs(G_raw)
    # 保存 WGS84 原始
    raw_path = os.path.join(OUTDIR, "kanazawa_raw.gpkg")
    edges_raw.to_file(raw_path, layer="edges", driver="GPKG")
    nodes_raw.to_file(raw_path, layer="nodes", driver="GPKG")
    print(f"原始：{len(nodes_raw)} nodes, {len(edges_raw)} edges → {raw_path}")

    # ② neatnet 简化（在原始 CRS 下执行也可）
    print(f"② neatnet 简化（iterations={NEAT_ITER}） …")
    edges_simplified = nn.simplify(edges_raw, iterations=NEAT_ITER)

    # ③ 统一投影到米制，便于后续长度/缓冲/聚合
    print("③ 投影到米制坐标 …")
    edges_m = edges_simplified.to_crs(epsg=PROJECT_EPSG)

    # ④ 由简化后的线构造“交叉口节点”，并计算近似度数
    print("④ 生成交叉口节点并计算度数 …")
    nodes_deg = build_nodes_degree(edges_m, tol_m=NODE_SNAP_TOL_M)

    # ⑤ 导出结果
    edges_out = os.path.join(OUTDIR, "kanazawa_neatnet_edges.gpkg")
    nodes_out = os.path.join(OUTDIR, "kanazawa_neatnet_nodes.gpkg")
    edges_m.to_file(edges_out, driver="GPKG")
    nodes_deg.to_file(nodes_out, driver="GPKG")
    print(f"简化线：{edges_out}")
    print(f"交叉口点（含度数）：{nodes_out}")

    # ⑥ 统计与 CSV
    print("⑥ 导出统计 …")
    # 统计度数>=6 的节点（例如你的立交需求）
    high = nodes_deg[nodes_deg["degree"] >= 6].copy()
    # 回投 WGS84 以便在 QGIS/网页底图中定位
    high_wgs = high.to_crs(epsg=4326)
    high_wgs["lon"] = high_wgs.geometry.x
    high_wgs["lat"] = high_wgs.geometry.y
    high_wgs[["lon", "lat", "degree"]].to_csv(
        os.path.join(OUTDIR, "nodes_degree_ge6.csv"), index=False, encoding="utf-8-sig"
    )

    # 总览
    edges_len_km = edges_m.length.sum() / 1000.0
    with open(os.path.join(OUTDIR, "summary.txt"), "w", encoding="utf-8") as f:
        f.write(f"PLACE: {PLACE}\n")
        f.write(f"filter: {CF}\n")
        f.write(f"neatnet iterations: {NEAT_ITER}\n")
        f.write(f"edges (raw): {len(edges_raw)}\n")
        f.write(f"edges (simplified): {len(edges_m)}\n")
        f.write(f"total length (km, simplified): {edges_len_km:.2f}\n")
        f.write(f"nodes (>=6 degree): {len(high)}\n")

    print("完成 ✅")

if __name__ == "__main__":
    main()
