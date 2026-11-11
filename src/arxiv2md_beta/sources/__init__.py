"""Source adapters: format-aware parsing that produces contract objects (ParsedArxivHtml, TeX project, web articles).

Data-flow layering: network (fetch) -> sources (parse to contracts) -> ir/builders (contracts -> DocumentIR).
"""
