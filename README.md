# Kartik Rashmin's Resume

This is a static resume site using local Material Web typography styles and a Material Web icon button loaded from esm.run. It needs no npm install or build step. The button requires an internet connection to load.

Open `index.html` locally or serve the repository root as a static site. The page colors and layout live in `css/style.css`.

## Updating the resume (LaTeX is the source of truth)

`resume/resume.tex` drives everything: the downloadable PDF **and** the
website content. Edit the `.tex`, then regenerate the site:

```sh
# update index.html from resume.tex
python3 scripts/update_site.py

# also compile a fresh PDF (needs pdflatex) and copy it into assets/
python3 scripts/update_site.py --compile

# or copy a PDF you compiled yourself (e.g. downloaded from Overleaf)
python3 scripts/update_site.py --pdf path/to/resume.pdf

# verify the site is in sync without changing anything (CI-style check)
python3 scripts/update_site.py --check
```

`scripts/update_site.py` (stdlib-only Python) parses the `\section`,
`\resumeSubheading`, `\resumeProjectHeading`, `\resumeItem`, `\href` and
skills-table constructs in `resume.tex` and rewrites only the regions of
`index.html` between `<!-- BEGIN GENERATED:... -->` /
`<!-- END GENERATED:... -->` markers (sidebar location + skills, and the
main Education → Leadership cards). Layout and `css/style.css` are never
touched. Project dates from the LaTeX headings are intentionally not shown
on the website (they cluttered the stack/link line).

Two website-only tweaks live as comments in `resume.tex` (they don't affect
the PDF):

```tex
% website-title: Saefr Photos – Private, Self-hosted Photo Gallery
% website-education-meta: 2024 – 2028, Mumbai University
```

### Automatic on GitHub

Pushing a change to `resume/resume.tex` triggers
`.github/workflows/update-resume-site.yml`, which compiles the PDF with
TeX Live, runs the same script, and commits the updated `index.html` +
`assets/documents/resume/KartikRashmin.pdf` back to the repo. It can also be
run manually from the Actions tab (`workflow_dispatch`). The compile step
uses the `texlive-full` Docker image (all packages in `resume.tex` are
included). Note the `\PassOptionsToPackage{dvipsnames}{color}` near the top
of `resume.tex`: without it, modern TeX Live fails with an option clash for
the `color` package (tikz/xcolor load it first).
