"""Abstract selection when LaTeXML emits an empty div before the real one."""

from __future__ import annotations

from arxiv2md_beta.sources.html.parser import parse_arxiv_html


def test_populated_abstract_div_is_selected() -> None:
    """The populated div wins when an empty one comes first (arXiv 2611.23068).

    ``soup.find(class_='ltx_abstract')`` returned the empty one and the whole
    abstract disappeared from the Markdown. All three consumers (plain text,
    abstract HTML, front matter) must agree on the populated div.
    """
    html = """<article class='ltx_document'>
      <div class='ltx_abstract' id='abstract1'><h6>Abstract</h6></div>
      <div class='ltx_abstract' id='abstract2'><h6>Abstract</h6>
        <p>Agent evolution follows a simple loop.</p></div>
      <figure class='ltx_figure' id='S0.F1'><figcaption>Figure 1: Teaser.</figcaption></figure>
      <section class='ltx_section'><h2>1 Introduction</h2><p>Body.</p></section>
    </article>"""

    parsed = parse_arxiv_html(html)

    assert parsed.abstract == "Agent evolution follows a simple loop."
    assert "Agent evolution follows a simple loop." in (parsed.abstract_html or "")
    # Front-matter figures follow the *populated* abstract, so they survive too.
    assert "S0.F1" in (parsed.front_matter_html or "")


def test_front_matter_without_abstract_div() -> None:
    """A poster-style title page has no ``ltx_abstract``; figures still survive."""
    html = """<article class='ltx_document'>
      <div class='ltx_para' id='p1'><svg id='p1.pic1' class='ltx_picture' width='10' height='10'>
        <path d='M0 0'/></svg></div>
      <figure class='ltx_figure' id='S0.F1'>
        <figcaption><span>Figure 1: An overview.</span></figcaption></figure>
      <section class='ltx_section'><h2>1 Introduction</h2><p>Body.</p></section>
    </article>"""

    parsed = parse_arxiv_html(html)
    assert parsed.abstract is None
    front_matter = parsed.front_matter_html or ""
    assert "p1.pic1" in front_matter
    assert "S0.F1" in front_matter


def test_figure_between_abstract_divs_is_kept() -> None:
    html = """<article class='ltx_document'>
      <div class='ltx_abstract' id='abstract1'><h6>Abstract</h6></div>
      <figure class='ltx_figure' id='S0.F1'><figcaption>Figure 1: Teaser.</figcaption></figure>
      <div class='ltx_abstract' id='abstract2'><h6>Abstract</h6><p>Real abstract body.</p></div>
      <section class='ltx_section'><h2>1 Introduction</h2><p>Body.</p></section>
    </article>"""

    parsed = parse_arxiv_html(html)
    assert parsed.abstract == "Real abstract body."
    assert "S0.F1" in (parsed.front_matter_html or "")


def test_wrapped_section_stops_front_matter_scan() -> None:
    """A section nested in a div must not make the scan swallow body figures."""
    html = """<article class='ltx_document'>
      <div class='ltx_para'><svg class='ltx_picture' width='10' height='10'><path d='M0 0'/></svg></div>
      <div class='ltx_page'>
        <section class='ltx_section'><h2>1 Intro</h2>
          <figure class='ltx_figure' id='S1.F2'><figcaption>Figure 2: Body.</figcaption></figure>
        </section>
      </div>
    </article>"""

    parsed = parse_arxiv_html(html)
    front_matter = parsed.front_matter_html or ""
    assert "S1.F2" not in front_matter
