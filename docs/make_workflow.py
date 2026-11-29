# Generates docs/workflow.svg, the block flowchart of the tool:
#   python3 docs/make_workflow.py docs/workflow.svg
import sys
W, H = 1600, 900
PW, PH = 184, 66          # process box
DW, DH = 156, 112         # decision diamond
TW, TH = 160, 58          # terminal
out = []
def add(s): out.append(s)

def lines(text, cx, cy, size=15, weight=500, color="#1f1d3d"):
    parts = text.split("\n"); lh = size * 1.25
    y0 = cy - (len(parts) - 1) * lh / 2 + size * 0.35
    for i, t in enumerate(parts):
        add(f'<text x="{cx}" y="{y0 + i*lh:.1f}" font-size="{size}" font-weight="{weight}" fill="{color}" text-anchor="middle">{t}</text>')

def proc(cx, cy, text, fill="#a9a2ff", stroke="#5b4ce6", w=PW, h=PH):
    add(f'<rect x="{cx-w/2}" y="{cy-h/2}" width="{w}" height="{h}" rx="10" fill="{fill}" stroke="{stroke}" stroke-width="1.5"/>')
    lines(text, cx, cy)

def term(cx, cy, text, fill="#ffd83d", stroke="#a88a00"):
    proc(cx, cy, text, fill, stroke, TW, TH)

def dec(cx, cy, text):
    add(f'<polygon points="{cx},{cy-DH/2} {cx+DW/2},{cy} {cx},{cy+DH/2} {cx-DW/2},{cy}" fill="#7db4ff" stroke="#2a6fd6" stroke-width="1.5"/>')
    lines(text, cx, cy, size=14)

def path(d, head=True):
    add(f'<path d="{d}" fill="none" stroke="#2b2b3a" stroke-width="1.6"{" marker-end=\"url(#a)\"" if head else ""}/>')

def label(x, y, text, vertical=False):
    w = 7.2 * len(text) + 12
    if vertical:
        add(f'<g transform="rotate(-90 {x} {y})"><rect x="{x-w/2}" y="{y-10}" width="{w}" height="20" fill="#fff" rx="3"/>'
            f'<text x="{x}" y="{y+4.5}" font-size="12.5" fill="#2b2b3a" text-anchor="middle">{text}</text></g>')
    else:
        add(f'<rect x="{x-w/2}" y="{y-10}" width="{w}" height="20" fill="#fff" rx="3"/>'
            f'<text x="{x}" y="{y+4.5}" font-size="12.5" fill="#2b2b3a" text-anchor="middle">{text}</text>')

def lane(y, text):
    add(f'<text x="34" y="{y}" font-size="12" font-weight="700" fill="#7b8193" letter-spacing=".08em">{text}</text>')

X = [110, 330, 550, 770, 990, 1210, 1430]
R1, R2, R3, R4 = 150, 370, 600, 800
hp, hd = PW/2, DW/2

add(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" font-family="Inter, \'Segoe UI\', Arial, sans-serif">')
add('<defs><marker id="a" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#2b2b3a"/></marker></defs>')
add(f'<rect width="{W}" height="{H}" fill="#f4f4f6"/>')
add('<text x="34" y="46" font-size="24" font-weight="700" fill="#1f1d3d">Design Fixation Analyzer: workflow</text>')
lane(R1 - 62, "1  REFERENCE DESIGN"); lane(R2 - 62, "2  ANONYMIZE THE SKETCH")
add(f'<text x="160" y="{R3 - 70}" font-size="12" font-weight="700" fill="#7b8193" letter-spacing=".08em">3  CODING, HUMAN COMPARISON AND RESULTS</text>')

# Row 1: reference design
term(X[0], R1, "Start")
proc(X[1], R1, "Choose reference\ndesign")
dec(X[2], R1, "Built-in\nwater bottle?")
proc(X[3], R1, "Upload reference\nimage")
proc(X[4], R1, "AI proposes the\nfeatures")
proc(X[5], R1, "Researcher edits\nthe feature list")
dec(X[6], R1, "List\nconfirmed?")
path(f"M{X[0]+TW/2},{R1} H{X[1]-hp}")
path(f"M{X[1]+hp},{R1} H{X[2]-hd}")
path(f"M{X[2]+hd},{R1} H{X[3]-hp}"); label((X[2]+hd+X[3]-hp)/2, R1, "No")
path(f"M{X[3]+hp},{R1} H{X[4]-hp}")
path(f"M{X[4]+hp},{R1} H{X[5]-hp}")
path(f"M{X[5]+hp},{R1} H{X[6]-hd}")
path(f"M{X[6]},{R1-DH/2} V{R1-80} H{X[5]} V{R1-PH/2}"); label((X[5]+X[6])/2, R1-80, "No: edit again")
# Yes paths to "feature list ready"
path(f"M{X[6]},{R1+DH/2} V{R2-PH/2}"); label(X[6], R1+DH/2+30, "Yes")
path(f"M{X[2]},{R1+DH/2} V{R1+105} H{X[6]}", head=False); label(X[2], R1+DH/2+22, "Yes")
add(f'<circle cx="{X[6]}" cy="{R1+105}" r="3.5" fill="#2b2b3a"/>')

# Row 2: anonymization (right to left)
proc(X[6], R2, "Feature list ready\n(component/shape/style)")
proc(X[5], R2, "Upload student\nsketch")
proc(X[4], R2, "Black out names,\nIDs, signatures")
dec(X[3], R2, "Whole image\nchecked?")
proc(X[2], R2, "Save clean copy\n(no metadata)")
dec(X[1], R2, "Passes\nprivacy gate?")
path(f"M{X[6]-hp},{R2} H{X[5]+hp}")
path(f"M{X[5]-hp},{R2} H{X[4]+hp}")
path(f"M{X[4]-hp},{R2} H{X[3]+hd}")
path(f"M{X[3]-hd},{R2} H{X[2]+hp}"); label((X[3]-hd+X[2]+hp)/2, R2, "Yes")
path(f"M{X[2]-hp},{R2} H{X[1]+hd}")
# No loops back to "Black out" along y=R2+95
path(f"M{X[3]},{R2+DH/2} V{R2+95}", head=False); label(X[3], R2+DH/2+16, "No")
path(f"M{X[1]},{R2+DH/2} V{R2+95} H{X[4]} V{R2+PH/2}"); label(X[1], R2+DH/2+16, "No")
label((X[1]+X[3])/2, R2+95, "changed or not anonymized")
# Yes from the gate down to coding
path(f"M{X[1]-hd},{R2} H{X[0]} V{R3-PH/2}"); label((X[0]+X[1]-hd)/2, R2, "Yes")

# Row 3: coding
proc(X[0], R3, "Send to GPT-4o,\nClaude and Grok")
dec(X[1], R3, "Valid\nanswer?")
proc(X[2], R3, "Code features: absent\n/ modified / copied")
proc(X[3], R3, "Count fixed\nfeatures")
dec(X[4], R3, "Human ratings\navailable?")
proc(X[5], R3, "Compare models\nwith human rater")
dec(X[6], R3, "≥ 3 sketches\nevaluated?")
path(f"M{X[0]+hp},{R3} H{X[1]-hd}")
path(f"M{X[1]+hd},{R3} H{X[2]-hp}"); label((X[1]+hd+X[2]-hp)/2, R3, "Yes")
path(f"M{X[2]+hp},{R3} H{X[3]-hp}")
path(f"M{X[3]+hp},{R3} H{X[4]-hd}")
path(f"M{X[4]+hd},{R3} H{X[5]-hp}"); label((X[4]+hd+X[5]-hp)/2, R3, "Yes")
path(f"M{X[5]+hp},{R3} H{X[6]-hd}")
path(f"M{X[4]},{R3-DH/2} V{R3-90} H{X[5]+hp+20} V{R3-3}"); label((X[4]+X[5])/2, R3-90, "No")
# next sketch loop
path(f"M{X[6]},{R3-DH/2} V{R3-110} H{X[5]} V{R2+PH/2}"); label((X[5]+X[6])/2+20, R3-110, "No: next sketch")
# invalid answer
proc(X[1], R4, "Record error and\nraw answer", fill="#ffb3ad", stroke="#c2413a")
path(f"M{X[1]},{R3+DH/2} V{R4-PH/2}"); label(X[1], (R3+DH/2+R4-PH/2)/2, "No")
# human rater input
proc(X[3], R4-50, "Human rater codes\nthe sketches (CSV / form)", fill="#c9f0d8", stroke="#12774a", w=200)
path(f"M{X[3]+100},{R4-50} H{X[4]} V{R3+DH/2}")

# Row 4: results
dec(X[6], R4, "")
out.pop(); out.pop()  # remove placeholder diamond
proc(X[6], R4, "Study-level\nstatistics")
proc(X[5], R4, "Export\nCSV / JSON")
term(X[4], R4, "Results")
path(f"M{X[6]},{R3+DH/2} V{R4-PH/2}"); label(X[6], (R3+DH/2+R4-PH/2)/2, "Yes")
path(f"M{X[6]-hp},{R4} H{X[5]+hp}")
path(f"M{X[5]-hp},{R4} H{X[4]+TW/2}")

# legend
ly = H - 34
for i, (fill, stroke, text) in enumerate([("#ffd83d", "#a88a00", "Start / end"), ("#a9a2ff", "#5b4ce6", "Step"),
                                          ("#7db4ff", "#2a6fd6", "Decision"), ("#c9f0d8", "#12774a", "Human input"),
                                          ("#ffb3ad", "#c2413a", "Error")]):
    x = 34 + i * 150
    add(f'<rect x="{x}" y="{ly-11}" width="22" height="16" rx="3" fill="{fill}" stroke="{stroke}"/>')
    add(f'<text x="{x+30}" y="{ly+2}" font-size="13" fill="#4a5062">{text}</text>')
add(f'<text x="{W-34}" y="{ly+2}" font-size="12" fill="#7b8193" text-anchor="end">Only anonymized sketches and the confirmed reference are sent to the model APIs.</text>')
add('</svg>')
open(sys.argv[1], "w").write("\n".join(out))
