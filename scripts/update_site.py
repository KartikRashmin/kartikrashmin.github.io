#!/usr/bin/env python3
"""Regenerate the resume website's dynamic sections from resume/resume.tex.

Source of truth: resume/resume.tex (same file that builds the PDF).
Output: the marked regions of index.html (LOCATION, SKILLS, MAIN).
Layout/CSS in index.html are never touched outside those markers.

Usage:
    python3 scripts/update_site.py                 # tex -> index.html
    python3 scripts/update_site.py --check         # exit 1 if site is stale
    python3 scripts/update_site.py --pdf resume/resume.pdf
                                                   # also copy a compiled PDF
                                                   # to assets/documents/resume/
    python3 scripts/update_site.py --compile       # run pdflatex (if installed)

Website-only tweaks that must not change the PDF can be made with LaTeX
comments directly above the relevant command in resume.tex:
    % website-title: Saefr Photos – Private, Self-hosted Photo Gallery
    % website-education-meta: 2024 – 2028, Mumbai University
"""
import argparse
import html
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TEX = ROOT / "resume" / "resume.tex"
DEFAULT_SITE = ROOT / "index.html"
PDF_DEST = ROOT / "assets" / "documents" / "resume" / "KartikRashmin.pdf"

# --------------------------------------------------------------------------
# Small LaTeX helpers (only the constructs this resume actually uses)
# --------------------------------------------------------------------------


def read_group(s, i):
    """Read a balanced {...} group starting at/after i. Return (content, end)."""
    while i < len(s) and s[i].isspace():
        i += 1
    if i >= len(s) or s[i] != "{":
        raise ValueError(f"expected '{{' at offset {i}: {s[i:i + 40]!r}")
    depth = 0
    start = i + 1
    while i < len(s):
        if s[i] == "{":
            depth += 1
        elif s[i] == "}":
            depth -= 1
            if depth == 0:
                return s[start:i], i + 1
        i += 1
    raise ValueError("unbalanced braces")


def find_command_groups(s, command):
    """Yield (start, [groups], end) for each \\command{g1}{g2}... in s."""
    token = "\\" + command
    i = 0
    while True:
        j = s.find(token, i)
        if j < 0:
            return
        # avoid matching longer command names sharing this prefix
        k = j + len(token)
        if k < len(s) and s[k].isalpha():
            i = k
            continue
        groups = []
        p = k
        try:
            while True:
                q = p
                while q < len(s) and s[q].isspace():
                    q += 1
                if q < len(s) and s[q] == "{":
                    g, p = read_group(s, p)
                    groups.append(g)
                else:
                    break
        except ValueError:
            break
        yield j, groups, p
        i = p


def extract_hrefs(s):
    """Return [(url, inner_tex)] for every \\href{url}{inner} in s."""
    out = []
    for _start, groups, _end in find_command_groups(s, "href"):
        if len(groups) >= 2:
            out.append((groups[0].strip(), groups[1]))
    return out


FORMAT_CMDS = ("textbf", "emph", "textit", "texttt", "underline", "small", "scshape")


def tex_to_text(s):
    """Convert the resume's inline LaTeX to plain (unescaped) text."""
    s = re.sub(r"\\\\\s*(?:\[\d+pt\])?", " ", s)  # \\ row breaks
    # \href{url}{inner} -> inner
    prev = None
    while prev != s:
        prev = s
        for _st, groups, _en in [(m[0], m[1], m[2]) for m in find_command_groups(s, "href")]:
            if len(groups) >= 2:
                whole_start = _st
                # reconstruct span by re-reading: find again from here
                _g1, e1 = read_group(s, s.index("{", whole_start))
                _g2, e2 = read_group(s, e1)
                s = s[:whole_start] + groups[1] + s[e2:]
                break
    for cmd in FORMAT_CMDS:
        prev = None
        while prev != s:
            prev = s
            for st, groups, en in find_command_groups(s, cmd):
                if groups:
                    s = s[:st] + groups[0] + s[en:]
                    break
    s = re.sub(r"\\[a-zA-Z]+", " ", s)          # leftover commands
    s = s.replace("{", " ").replace("}", " ").replace("$", " ")
    s = s.replace("~", " ").replace("\\%", "%").replace("\\&", "&")
    s = s.replace("--", "–").replace("``", '"').replace("''", '"')
    s = re.sub(r"\s+", " ", s).strip(" |")
    return s.strip()


def split_dollar_pipes(s):
    """Split on $|$ / $| segment separators, keeping plain | characters."""
    return re.split(r"\$\|\$|\$\||\|\$", s)


def esc(s):
    return html.escape(s, quote=False)


def esc_url(s):
    return html.escape(s.strip(), quote=True)


def localise_url(url):
    """kartikrashmin.me/assets/... hrefs become relative ./assets/... links."""
    prefix = "https://kartikrashmin.me/"
    if url.startswith(prefix):
        return "./" + url[len(prefix):]
    return url


def cert_link_html(url, inner_tex):
    text = tex_to_text(inner_tex)
    label = text if text.lower().startswith("verify") else f"View {text}"
    return (
        '                    <a class="accent-text cert-link"\n'
        f'                       href="{esc_url(localise_url(url))}"\n'
        '                       target="_blank"\n'
        '                       rel="noopener noreferrer">'
        f'{esc(label)} <i class="mdi mdi-open-in-new cert-link-icon"></i></a>'
    )


def bullets_html(items):
    out = ['                    <ul class="md-typescale-body-large">']
    for it in items:
        out.append(f"                        <li>{esc(tex_to_text(it))}</li>")
    out.append("                    </ul>")
    return "\n".join(out)


def items_between(s, start, end):
    segment = s[start:end]
    return [g[0] for _st, g, _en in find_command_groups(segment, "resumeItem") if g]


# --------------------------------------------------------------------------
# Parsing resume.tex
# --------------------------------------------------------------------------


def strip_comments(body):
    out_lines = []
    for line in body.splitlines():
        # keep \% escaped percent
        line = line.replace("\\%", "\x00")
        if "%" in line:
            line = line[: line.index("%")]
        out_lines.append(line.replace("\x00", "\\%"))
    return "\n".join(out_lines)


def parse_document(tex):
    body = tex[tex.index(r"\begin{document}"):]
    directives = []  # (pos, key, value) from % website-... comments
    for m in re.finditer(r"%+\s*website-([a-z-]+):\s*(.+)", body):
        directives.append((m.start(), m.group(1), m.group(2).strip()))
    clean = strip_comments(body)

    # --- heading: name / location / contact hrefs / phone ---
    center = clean[clean.index(r"\begin{center}"):clean.index(r"\end{center}")]
    lines = [ln.strip() for ln in center.splitlines() if ln.strip()]
    # line with the name ends in \\ ; the next line is the location
    location = ""
    for idx, ln in enumerate(lines):
        if "Kartik Rashmin" in ln and idx + 1 < len(lines):
            location = re.sub(r"\\\\.*$", "", lines[idx + 1]).strip().strip("\\").strip()
            location = re.sub(r"\s+", " ", location)
            break
    contact_hrefs = [u for u, _i in extract_hrefs(center)]
    phone_m = re.search(r"\+\d[\d ]*\d", center)
    phone = re.sub(r"\s+", " ", phone_m.group(0)).strip() if phone_m else ""

    # --- sections ---
    sections = []  # (name_tex, chunk with offsets into clean)
    heads = list(find_command_groups(clean, "section"))
    for n, (st, groups, en) in enumerate(heads):
        end = heads[n + 1][0] if n + 1 < len(heads) else len(clean)
        if r"\end{document}" in clean[en:end]:
            end = clean.index(r"\end{document}", en)
        sections.append((tex_to_text(groups[0]), clean[en:end], en))

    parsed = {
        "location": location,
        "contact_hrefs": contact_hrefs,
        "phone": phone,
        "directives": directives,
        "sections": {},
    }
    for name, chunk, _off in sections:
        parsed["sections"][name] = chunk
    return parsed


def parse_skills(chunk):
    rows = []
    for m in re.finditer(r"\\textbf\{([^}]*)\}\s*&\s*(.*?)(?=\n\s*\n|\\end\{tabular\})", chunk, re.S):
        label = tex_to_text(m.group(1))
        items = tex_to_text(m.group(2))
        items = re.sub(r"\\\[2pt\]", "", items)
        items = [i.strip() for i in items.split(",") if i.strip()]
        rows.append((label, items))
    if not rows:
        raise ValueError("no skill rows parsed from Technical Skills section")
    return rows


def parse_subheadings(chunk, command="resumeSubheading", ngroups=4):
    """Entries: dict(groups, bullets) split at each heading command."""
    heads = list(find_command_groups(chunk, command))
    entries = []
    for n, (st, groups, en) in enumerate(heads):
        if len(groups) < ngroups:
            raise ValueError(f"{command} with {len(groups)} groups, expected {ngroups}")
        end = heads[n + 1][0] if n + 1 < len(heads) else len(chunk)
        entries.append({"groups": groups[:ngroups], "bullets": items_between(chunk, en, end), "start": st})
    return entries


# --------------------------------------------------------------------------
# HTML generation (matches the hand-written site's structure exactly)
# --------------------------------------------------------------------------


def skills_html(rows):
    out = ["                    <ul>"]
    for n, (label, items) in enumerate(rows):
        if n:
            out.append("")
        out.append("                        <li>")
        out.append(f'                            <p class="md-typescale-body-small">{esc(label)}</p>')
        out.append(f'                            <p class="md-typescale-body-medium">{" | ".join(esc(i) for i in items)}</p>')
        out.append("                        </li>")
    out.append("                    </ul>")
    return "\n".join(out)


def card_open(title, comment):
    return (
        f"            <!-- {comment} -->\n"
        f'            <section class="resume-card">\n'
        f'                <h2 class="md-typescale-display-small">{esc(title)}</h2>'
    )


def education_html(entry, meta_prefix):
    title, _right, subtitle, where = entry["groups"]
    parts = [tex_to_text(p) for p in split_dollar_pipes(subtitle)]
    degree = parts[0] if parts else tex_to_text(subtitle)
    meta_bits = [b for b in [meta_prefix, tex_to_text(where)] if b]
    out = [
        card_open("Education", "Education Section"),
        "                <section>",
        f'                    <h3 class="md-typescale-title-large accent-text">{esc(tex_to_text(title))}</h3>',
        f'                    <p class="md-typescale-body-large">{esc(degree)}</p>',
        f'                    <p class="md-typescale-body-medium">{" | ".join(esc(b) for b in meta_bits)}</p>',
    ]
    extra = [p.replace("/10", " / 10") for p in parts[1:] if p]
    if extra:
        out.append('                    <ul class="md-typescale-body-large">')
        for e in extra:
            out.append(f"                        <li>{esc(e)}</li>")
        out.append("                    </ul>")
    out += ["                </section>", "            </section>"]
    return "\n".join(out)


def subheading_entry_html(entry, meta_mode):
    """Experience / Achievements / Leadership entry from a resumeSubheading."""
    title, right, subtitle, where = entry["groups"]
    hrefs = extract_hrefs(subtitle) + extract_hrefs(where)
    plain_where = tex_to_text(where)
    segs = [tex_to_text(seg) for seg in split_dollar_pipes(subtitle) if "\\href" not in seg]
    sub_clean = " | ".join(x for x in segs if x)
    meta_parts = [tex_to_text(right)]
    if meta_mode == "experience" and plain_where:
        meta_parts.append(plain_where)
    meta_parts = [p for p in meta_parts if p]
    out = [
        "                <section>",
        f'                    <h3 class="md-typescale-title-large accent-text">{esc(tex_to_text(title))}</h3>',
        f'                    <p class="md-typescale-body-large">{esc(sub_clean)}</p>',
    ]
    if meta_parts:
        out.append(f'                    <p class="md-typescale-body-medium">{" | ".join(esc(p) for p in meta_parts)}</p>')
    if entry["bullets"]:
        out.append(bullets_html(entry["bullets"]))
    if hrefs:
        out.append(cert_link_html(*hrefs[0]))
    out.append("                </section>")
    return "\n".join(out)


def subheading_card_html(title, comment, chunk, meta_mode):
    entries = parse_subheadings(chunk)
    if not entries:
        raise ValueError(f"no entries parsed in section {title!r}")
    body = "\n\n".join(subheading_entry_html(e, meta_mode) for e in entries)
    return f"{card_open(title, comment)}\n\n{body}\n\n            </section>"


def project_entry_html(entry, title_override):
    left, _date = entry["groups"][0], entry["groups"][1]
    segments = split_dollar_pipes(left)
    first = segments[0].strip()
    # "Name -- subtitle" or just "Name"
    m = re.match(r"\\textbf\{(.*?)\}\s*(?:--\s*(.*))?$", first, re.S)
    if m:
        pname = tex_to_text(m.group(1))
        psub = tex_to_text(m.group(2)) if m.group(2) else ""
        title = f"{pname} – {psub}" if psub else pname
    else:
        title = tex_to_text(first)
    if title_override:
        title = title_override
    stack = ""
    links = []
    for seg in segments[1:]:
        seg_hrefs = extract_hrefs(seg)
        if seg_hrefs:
            links.extend(seg_hrefs)
        elif not stack:
            stack = tex_to_text(seg).replace(", ", " · ")
    stack_line = esc(stack)
    if links:
        anchors = []
        for n, (url, inner) in enumerate(links):
            sep = " | " if n < len(links) - 1 else ""
            anchors.append(f'<a href="{esc_url(localise_url(url))}" style="color: inherit;">{esc(tex_to_text(inner))}{sep}</a>')
        stack_line = (stack_line + " | " if stack_line else "") + " ".join(anchors)
    out = [
        "                <section>",
        f'                    <h3 class="md-typescale-title-large accent-text">{esc(title)}</h3>',
        f'                    <p class="md-typescale-body-large">{stack_line}</p>',
    ]
    if entry["bullets"]:
        out.append(bullets_html(entry["bullets"]))
    out.append("                </section>")
    return "\n".join(out)


def main_card_html(parsed):
    sections = parsed["sections"]
    order = []
    meta_prefix = ""
    for _pos, key, val in parsed["directives"]:
        if key == "education-meta":
            meta_prefix = val
    for name, chunk in sections.items():
        if name == "Education":
            entries = parse_subheadings(chunk)
            order.append(education_html(entries[0], meta_prefix))
        elif name == "Technical Skills":
            continue  # sidebar only
        elif name == "Experience":
            order.append(subheading_card_html("Experience", "Experience Section", chunk, "experience"))
        elif name == "Projects":
            order.append(_projects_card_html(section_raw(parsed, name), chunk, parsed))
        elif name == "Achievements & Certifications":
            order.append(subheading_card_html("Achievements & Certifications",
                                               "Achievements & Certifications Section", chunk, "plain"))
        elif name == "Leadership & Activities":
            order.append(subheading_card_html("Leadership & Activities",
                                              "Leadership & Activities Section", chunk, "plain"))
        else:
            raise ValueError(f"unknown \\section{{{name}}} in resume.tex -- "
                             "add a mapping in update_site.py")
    return "\n\n".join(order)


def section_raw(parsed, _name):
    return parsed.get("_raw_sections", {}).get(_name, "")


def _projects_card_html(raw_chunk, clean_chunk, parsed):
    entries = parse_subheadings(clean_chunk, command="resumeProjectHeading", ngroups=2)
    if not entries:
        raise ValueError("no projects parsed")
    overrides = {}
    if raw_chunk:
        # positions of headings and % website-title comments in the RAW chunk
        comment_pos = [(m.start(), m.group(1).strip())
                       for m in re.finditer(r"%+\s*website-title:\s*(.+)", raw_chunk)]
        heading_starts = [st for st, _g, _e in find_command_groups(raw_chunk, "resumeProjectHeading")]
        for ci, (cpos, val) in enumerate(comment_pos):
            for hi, hpos in enumerate(heading_starts):
                if hpos > cpos:
                    overrides.setdefault(hi, val)
                    break
    body = "\n\n".join(project_entry_html(e, overrides.get(i)) for i, e in enumerate(entries))
    return f"{card_open('Projects', 'Projects Section')}\n\n{body}\n\n            </section>"


# --------------------------------------------------------------------------
# Site patching
# --------------------------------------------------------------------------


def replace_region(site, name, new_content):
    begin = f"<!-- BEGIN GENERATED:{name} -->"
    end = f"<!-- END GENERATED:{name} -->"
    pat = re.compile(r"^([ \t]*)" + re.escape(begin) + r".*?" + re.escape(end), re.S | re.M)
    m = pat.search(site)
    if not m:
        raise ValueError(f"markers for GENERATED:{name} not found in index.html")
    indent = m.group(1)
    return pat.sub(lambda _m: f"{indent}{begin}\n{new_content}\n{indent}{end}", site, count=1)


def patch_contacts(site, parsed):
    hrefs = parsed["contact_hrefs"]
    mail = next((u for u in hrefs if u.startswith("mailto:")), None)
    github = next((u for u in hrefs if "github.com/" in u), None)
    linkedin = next((u for u in hrefs if "linkedin.com/" in u), None)
    leetcode = next((u for u in hrefs if "leetcode.com/" in u), None)

    if mail:
        addr = mail[len("mailto:"):]
        site = re.sub(r'(<a\s+href=")mailto:[^"]*("[^>]*>)[^<]*<',
                      lambda m: m.group(1) + esc_url(mail) + m.group(2) + f"{esc(addr)}<", site, count=1)
    if github:
        user = github.rstrip("/").split("/")[-1]
        site = re.sub(r'(<a\s+href=")https://github\.com/[^"]*("[^>]*>)[^<]*<',
                      lambda m: m.group(1) + esc_url(github) + m.group(2) + f"github.com/{esc(user)}<", site, count=1)
    if linkedin:
        slug = linkedin.rstrip("/").split("/")[-1]
        site = re.sub(r'(<a\s+href=")https://linkedin\.com/[^"]*("[^>]*>)[^<]*<',
                      lambda m: m.group(1) + esc_url(linkedin) + m.group(2) + f"linkedin.com/in/{esc(slug)}<", site, count=1)
    if leetcode:
        user = leetcode.rstrip("/").split("/")[-1]
        site = re.sub(r'(<a\s+href=")https://leetcode\.com/[^"]*("[^>]*>)[^<]*<',
                      lambda m: m.group(1) + esc_url(leetcode) + m.group(2) + f"leetcode.com/u/{esc(user)}<", site, count=1)
    if parsed["phone"]:
        site = re.sub(r"(<span>)\+\d[\d ]*\d(</span>)",
                      lambda m: m.group(1) + parsed["phone"] + m.group(2), site, count=1)
    return site


def build(tex_path, site_path):
    tex = tex_path.read_text(encoding="utf-8")
    parsed = parse_document(tex)
    # raw (unstripped) section chunks, for % website-title comments
    body_start = tex.index(r"\begin{document}")
    raw_body = tex[body_start:]
    raw_clean_heads = list(find_command_groups(strip_comments(raw_body), "section"))
    raw_sections = {}
    # recompute raw chunk boundaries by section name order in raw text
    raw_heads = [(m.start(), m.group(1)) for m in re.finditer(r"\\section\{([^}]*)\}", raw_body)]
    for n, (st, name) in enumerate(raw_heads):
        end = raw_heads[n + 1][0] if n + 1 < len(raw_heads) else len(raw_body)
        raw_sections[tex_to_text(name)] = raw_body[st:end]
    parsed["_raw_sections"] = raw_sections

    site = site_path.read_text(encoding="utf-8")
    site = replace_region(site, "LOCATION", f'                            <span>{esc(parsed["location"])}</span>')
    # LOCATION replacement above replaced the whole <span> line content region;
    # normalize: region content is just the span element.
    skills = skills_html(parse_skills(parsed["sections"]["Technical Skills"]))
    site = replace_region(site, "SKILLS", skills)
    site = replace_region(site, "MAIN", main_card_html(parsed))
    site = patch_contacts(site, parsed)
    return site


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tex", type=Path, default=DEFAULT_TEX)
    ap.add_argument("--site", type=Path, default=DEFAULT_SITE)
    ap.add_argument("--pdf", type=Path, help="compiled PDF to copy into assets/documents/resume/")
    ap.add_argument("--compile", action="store_true", help="run pdflatex in the tex dir first")
    ap.add_argument("--check", action="store_true", help="exit 1 if index.html is not up to date")
    args = ap.parse_args(argv)

    if args.compile:
        pdflatex = shutil.which("pdflatex")
        if not pdflatex:
            print("warning: pdflatex not found, skipping compilation", file=sys.stderr)
        else:
            for _ in range(2):
                subprocess.run([pdflatex, "-interaction=nonstopmode", args.tex.name],
                               cwd=args.tex.parent, check=True,
                               stdout=subprocess.DEVNULL)
            args.pdf = args.tex.with_suffix(".pdf")
            print(f"compiled {args.pdf}")

    new_site = build(args.tex, args.site)
    old_site = args.site.read_text(encoding="utf-8")
    if args.check:
        if new_site != old_site:
            print("index.html is out of date with resume.tex -- run scripts/update_site.py",
                  file=sys.stderr)
            return 1
        print("index.html is up to date")
        return 0

    if new_site != old_site:
        args.site.write_text(new_site, encoding="utf-8")
        print(f"updated {args.site}")
    else:
        print("index.html already up to date")

    if args.pdf:
        if not args.pdf.is_file():
            print(f"error: PDF not found: {args.pdf}", file=sys.stderr)
            return 2
        PDF_DEST.parent.mkdir(parents=True, exist_ok=True)
        if args.pdf.resolve() != PDF_DEST.resolve():
            shutil.copyfile(args.pdf, PDF_DEST)
        print(f"copied PDF -> {PDF_DEST}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
