"""Offline checks: python tests/test_bot.py"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import find_papers as f

# Fixed settings, so that editing settings.yaml cannot make these checks fail.
CFG = {"terms": ["dwarf nova", "AM CVn", "cataclysmic variables"], "ambiguous": ["polars"],
       "context": ["accretion", "cyclotron"], "exclude": ["arXiv:2607.18054", "https://doi.org/10.1/ABC"]}


def paper(title, author="A. Author", doi="", arxiv_id="", day="2026-12-01", journal=""):
    return {"title": title, "first_author": author, "doi": doi, "arxiv_id": arxiv_id,
            "date": day, "journal": journal, "abstract": ""}


def nothing(_):
    return None


def test_filter():
    assert f.found_in("A new Dwarf-Nova", "", CFG) == "title"
    assert f.found_in("Hidden", "the AM~CVn star", CFG) == "abstract"
    assert f.found_in("Hidden", "the <i>AM CVn</i> star", CFG) == "abstract"
    assert f.found_in("X-ray spectra of polars", "accretion onto white dwarfs", CFG) == "title"
    assert f.found_in("Polar jets on the Sun", "polar field and accretion", CFG) is None
    assert f.found_in("Pulsar polar caps", "cyclotron lines", CFG) is None
    assert f.found_in("A dwarf novel", "", CFG) is None
    assert f.found_in("RS CVn stars", "AM CVnx", CFG) is None
    for title in ("The polar IL Leo in a low state", "Spectroscopy of the Polar V379 Vir",
                  "The polar IGR J19552+0044"):
        assert f.found_in(title, "", CFG) == "title", title
        assert f.found_in(title, "", {**CFG, "ambiguous": []}) is None


def test_settings_file_can_be_read():
    assert f.load_settings()["terms"]


def test_exclude():
    assert f.excluded(paper("a", arxiv_id="2607.18054"), CFG)
    assert f.excluded(paper("a", doi="10.1/abc"), CFG)
    assert not f.excluded(paper("a", doi="10.1/abd", arxiv_id="2607.18055"), CFG)


def test_preprint_then_published():
    rows = []
    assert f.add_arxiv(rows, paper("Spin of the polar X1", arxiv_id="2612.1"), "title")
    assert rows[0]["doi"] == "10.48550/arXiv.2612.1"
    assert not f.add_arxiv(rows, paper("Spin of the polar X1", arxiv_id="2612.1"), "title")
    published = paper("The spin of the polar X1", doi="10.1/A", journal="MNRAS")
    assert not f.add_journal(rows, published, "title", nothing)
    assert (len(rows), rows[0]["doi"], rows[0]["journal"]) == (1, "10.1/A", "MNRAS")


def test_published_then_preprint():
    rows = []
    assert f.add_journal(rows, paper("Spin of X1", doi="10.1/A", journal="MNRAS"), "title", nothing)
    assert rows[0]["source"] == "journal only"
    assert not f.add_arxiv(rows, paper("Spin of X1", arxiv_id="2612.1"), "title")
    assert (len(rows), rows[0]["source"], rows[0]["doi"]) == (1, "arXiv", "10.1/A")


def test_older_preprint_found_by_search():
    rows = []
    old = paper("Spin of X1", arxiv_id="2601.1", day="2026-01-05")
    assert f.add_journal(rows, paper("Spin of X1!", doi="10.1/A"), "title", lambda p: old)
    assert (len(rows), rows[0]["date"], rows[0]["doi"]) == (1, "2026-12-01", "10.1/A")


def test_journal_only_is_checked_again():
    rows = []
    published = paper("Spin of X1", doi="10.1/A")
    assert f.add_journal(rows, published, "title", nothing)
    assert not f.add_journal(rows, published, "title", lambda p: paper("Old name", arxiv_id="2601.1"))
    assert (len(rows), rows[0]["source"], rows[0]["arxiv_id"]) == (1, "arXiv", "2601.1")
    # The two versions were listed separately before
    rows = []
    f.add_arxiv(rows, paper("Old name", arxiv_id="2601.1"), "title")
    f.add_journal(rows, published, "title", nothing)
    assert len(rows) == 2
    assert not f.add_journal(rows, published, "title", lambda p: paper("Old name", arxiv_id="2601.1"))
    assert (len(rows), rows[0]["arxiv_id"], rows[0]["doi"]) == (1, "2601.1", "10.1/A")


def test_different_papers_stay_apart():
    rows = []
    f.add_arxiv(rows, paper("Light curves of CVs. I", arxiv_id="1"), "title")
    f.add_arxiv(rows, paper("Light curves of CVs. II", arxiv_id="2"), "title")
    f.add_journal(rows, paper("Hot stars", doi="10.1/A"), "title", nothing)
    f.add_journal(rows, paper("Hot stars", doi="10.1/B"), "title", nothing)
    assert len(rows) == 4


def test_title_matching():
    assert f.similarity("Survey of CVs. II", "Survey of CVs. III") == 0
    assert f.similarity("The dwarf nova V1504 Cyg in outburst", "The dwarf nova V344 Cyg in outburst") == 0
    assert f.similarity("A deeply eclipsing, X-ray bright CV", "A Deeply Eclipsing, X-Ray-bright CV") == 1
    assert f.similarity("The dwarf nova SS Cyg in a long outburst", "The dwarf nova Z Cam in a long outburst") == 0
    assert f.similarity("The dwarf nova V1504 Cyg in outburst", "The dwarf nova SS Cyg in outburst") == 0
    assert f.best_match("XMM-Newton observations of the highest field polar AR UMa", [paper(
        "XMM-Newton observations of the highest field polar AR UMa: An extreme case of soft-blobby accretion")])
    assert f.best_match("On the Nature of the Be Star/White Dwarf System Nova FQ Circinus",
                        [paper("On the Nature of the BeWD System Nova FQ Circinus")])
    rows = []
    f.add_arxiv(rows, paper("Photometry of the dwarf nova Z Cha in outburst", arxiv_id="1"), "title")
    f.add_arxiv(rows, paper("Photometry of the dwarf nova VW Hyi in outburst", arxiv_id="2"), "title")
    f.add_journal(rows, paper("Photometry of dwarf nova VW Hyi in outburst", doi="10.1/B"), "title", nothing)
    assert [r["doi"] for r in rows] == ["10.48550/arXiv.1", "10.1/B"]


def test_retitled_paper_found_by_abstract():
    words = "alpha bravo charlie delta echoes foxtrot golfing hotel india juliet kilos limas mikes " \
            "november oscar papas quebec romeo sierra tango uniform victor whiskey"
    old = {**paper("Completely other name", arxiv_id="2601.1"), "abstract": words}
    new = {**paper("Spin of X1", doi="10.1/A"), "abstract": words + " extra"}
    original, f.arxiv_search = f.arxiv_search, lambda query, limit=None: [old]
    try:
        assert f.find_on_arxiv(new, CFG) is old
        assert f.find_on_arxiv({**new, "abstract": ""}, CFG) is None
        old["doi"] = "10.1/other-article"
        assert f.find_on_arxiv(new, CFG) is None
    finally:
        f.arxiv_search = original


def test_subtitle():
    item = {"title": ["AR UMa"], "subtitle": ["An extreme case"], "DOI": "10.1/A",
            "created": {"date-time": "2026-12-01T00:00:00Z"}}
    assert f.crossref_paper(item, f.date(2026, 11, 1))["title"] == "AR UMa: An extreme case"
    assert f.crossref_paper({**item, "issued": {"date-parts": [[1999]]}}, f.date(2026, 11, 1)) is None


def test_names():
    assert f.surname("Krystian Iłkiewicz") == "ilkiewicz"
    assert f.same_author("Yucheng Gu", "Gu Yucheng")
    assert not f.same_author("A. Smith", "A. Jones")
    assert f.surname("Daniel Mendoza-Fredes") == "mendoza-fredes"
    assert f.surname("Dicle Zengin Çamurdan") == "camurdan"


def test_save_and_load():
    rows = []
    f.add_journal(rows, paper('A "quoted", <i>odd</i> | title', doi="10.1/(A)"), "title", nothing)
    f.add_arxiv(rows, paper("AM~CVn at $4^\\circ$ < 5", arxiv_id="2612.03590"), "title")
    with tempfile.TemporaryDirectory() as d:
        f.save(rows, Path(d))
        assert f.load(Path(d) / "papers.csv") == rows
        assert "arXiv:2612.03590" in (Path(d) / "papers.csv").read_text()
        page = (Path(d) / "index.html").read_text()
        assert "AM CVn at 4° &lt; 5" in page
        assert "https://doi.org/10.1/%28A%29" in page
        assert "&quot;quoted&quot;, &lt;i&gt;odd&lt;/i&gt; | title" in page and page.count("<time") == 2


def test_formulas():
    assert f.title_html(r"$M_{\rm ejecta}$$>$$M_1$") == "M<sub>ejecta</sub>&gt;M<sub>1</sub>"
    assert f.title_html(r"4$^\circ$ $\times$ 6$^{\circ}$") == "4° × 6°"
    assert f.title_html(r"J02$$\boldsymbol{+}$$40, $10^{-3}$") == "J02+40, 10<sup>−3</sup>"
    assert f.title_html(r"\textit{Chandra} & <b> costs $5") == "<i>Chandra</i> &amp; &lt;b&gt; costs $5"


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print("ok", name)
