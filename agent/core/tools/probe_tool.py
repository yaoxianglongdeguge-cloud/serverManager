# -*- coding: utf-8 -*-
"""机器探针工具：probe（12 类信息 + inventory）。"""
import probe

def tool_probe(area: str = "system", detail: bool = False):
    try:
        return probe.run(area=area, detail=detail)
    except Exception as e:
        return {"error": f"probe 执行异常：{e}"}
