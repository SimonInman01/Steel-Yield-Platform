---
name: "us-sheet-bom-and-scale"
description: "Use when reading a US shop sheet (ANSI B page, AISC sections, feet and inches, a BILL OF MATERIAL) in pdf_fabrication_interpreter: binding its table columns, parsing imperial figures, and establishing what on the sheet is to scale."
---

# Getting a US shop sheet to read at all

This is about the step before features: naming the parts and settling the
scale. A sheet that fails here produces an empty project, and it fails here
quietly - the bill of material is found, the table is read, and no part comes
out of it. Every failure below was paid for on the ACY9 beams (107B42-107B62,
KERR², Albuquerque).

For what happens after - holes, slots, copes, welds, positions - see the
feature-detection skill. This one gets you to the point where that can start.

## Knowing the sheet

ANSI B page, 17 x 11 inches. AISC sections (W, HSS, L), ASTM grades (A992 for
members, A36 for plates and angles), feet-inches-fractions throughout, and a
**BILL OF MATERIAL** where a Dutch sheet has a cutting list. Tekla, issued by a
US detailer.

It is not the Dutch MERK or KOLOM sheet, which is metric with a cutting list,
and not the bare Tekla export, which has no title block at all.

## The bill of material

Seven ways this table defeats a reader written for a cutting list. All seven
have to be right before one part appears.

**The profile column is headed "Description".** Not Profile, not Section. A row
with no profile is skipped, so this alone takes a table read in full to zero
parts. It belongs in the notation profile (`rules/notation/us_bom.yaml`) along
with "Piece Mark", "Steel Grade" and "Qty Ea.".

**Headings stack over three lines.** "Qty" over "Ea.", "Qty" over "Tot",
"Piece" over "Mark", "Steel" over "Grade", with "Description" and "Length" on a
line of their own between them. Read one line at a time the table binds three
columns of nine. Take the header as a band of up to three consecutive lines,
close together, and keep the band that names the most columns.

**The header's y is the band's bottom, not its top.** Take the top and the rest
of the heading is read as data - and "Weight / Total" then trips the totals test
and ends the row scan before a single row is looked at.

**Two columns are headed "Qty".** Each and total. Qty Ea. is what a cutting list
means by quantity; Qty Tot is per drawing and would multiply every fitting by
the number of assemblies. Bind one and the other still occupies the page: left
out of the column-bound reckoning, the piece mark column stretches back over it
and every plate comes back marked 2, 4 and 6, which are its quantities. **A
repeated heading cannot be read, but it must hold its ground.**

**The outermost column needs a bounded margin.** Given the run of the page it
reaches past its own heading into the title block: four sheets came back with
members profiled "DRAWN BY". Cap it at about 26 pt.

**Where two headings name the same column, take the leftmost.** On some layouts
the title block's own "DESCRIPTION" shares a text line with the table's, and
taken instead of it the profile column binds eighty points away.

**The main member row often carries no piece mark.** The line above is the
assembly line (`2 | 107B42 | BEAMS`) and the next is what the assembly is made
from. Carry the mark down rather than dropping the row - dropping it loses the
member and leaves a drawing of nothing but its fittings.

## Imperial figures

**Strip the marks before parsing.** This issuer writes `24'-8 7/16"`; SDS2
writes the same dimension `24-8 7/16`. A parser that takes one reads half the
sheets it is given.

**Whole inches must end at a space or at the end of the text**, or `13/16` reads
as 1 3/16.

**A stacked fraction is not a number in the page text.** `3 1/2` reaches a text
extractor as the glyphs 3, 1, 2 and a solidus. Any reader matching a plain
decimal takes that as three hundred and twelve.

**So a decimal-numeral scale anchor must refuse an imperial sheet outright.**
On these beams it gave scales of 24.75 and 49.5 pt/mm - a page 432 mm wide
claiming to be drawn at twenty metres. Detect feet and inch marks (two or more,
so a stray quote in a note does not count) and return nothing. Reading the
fractions is separate work; reading them wrongly is worse than not reading them.

## Scale: what is to scale and what is not

**The sections and the member depth are at 1 inch = 1 foot.** Measured on
107B42 as 0.236220 pt/mm, which is 6.000 pt per inch exactly. Six independent
figures agree within 0.06 mm: the member depth 26 3/4", plate lengths 1'-0",
0'-11" and 0'-7 1/2", and the plate width 4 5/8" in two different sections.

**The member's length is not to scale.** 24'-8 7/16" at that scale is 1779 pt
and the view is 562 pt - compressed 3.16 to 1. The depth is true and the length
is squashed to fit the page. **Nothing along the member may be measured**; the
printed stations are the only reading. A reader that measures them puts every
fitting at about a third of its true position.

**Each sheet has its own scale.** A 42-foot beam and a 13-foot beam cannot share
one on a 17 x 11 page. Never carry a scale from one sheet to the next, and never
assume 1:12 without measuring it on that sheet.

**The sections are true in both axes**, so they are where a plate's size can be
measured when the bill does not give it.

## Finding the elevation

The hard part, and three heuristics that do not work:

- The longest horizontals are the **sheet border** - 1152 x 720 pt at (36, 36).
- The most regular parallel pairs are the **bill of material's own table rows** -
  uniform 20.25 pt spacing, 418 pt wide, on every sheet in the set. A pair
  finder locks onto them every time.
- The tallest vertical at the leftmost x is usually a dimension extension line
  or a section flag, not the member.

What the member elevation actually is: two long horizontals of near-identical
length over the same run of page, separated by the member depth at the sheet's
own scale, in the drawing area and not the table band. Test the hypothesis
directly - look up the member's catalogue depth and ask whether such a pair
exists - rather than searching for a scale and hoping.

## Checking it: overlay the sheet

The fastest proof that a scale is right, and the fastest refutation when it is
wrong. Draw the bill-of-material sizes over the PDF at the candidate scale and
look at it: plate boxes in the sections, a depth band across the elevation, the
member length as a bar. Boxes land on the drawn steel or they do not, and a
length bar running off the page says more about the view than any residual.

A numeric residual can be small for the wrong reason. A picture cannot.

## What the sheet states outside the bill

Worth reading, and easy to miss:

- `W | 26 3/4" x 7/16"` and `F | 10" x 5/8"` - the web and flange sizes, an
  independent cross-check on the section the bill names.
- `13/16Ø U.N.O` in the title block - the standard hole, 3/4" bolt clearance.
- Slot callouts in the views: `(1 1/16"x1 5/16") SLOTS`.
- Electrodes (E70XX), surface prep, TOS elevation, and shop notes on re-entrant
  cuts and field welds.

A slot called at the standard hole width rather than oversize is worth raising
before anything is cut: on this set 107B62 calls 13/16" where the other five
slotted sheets call 1 1/16".

## Pitfalls already paid for

- **A function that returns two shapes.** `generate_welds` returned a short dict
  where there was no main member and the long one everywhere else, and the CLI
  printer assumed the long one. Fifteen sheets wrote their IFC and then died
  printing the weld line, which reads as a conversion that failed.
- **An ordinate chain on a broken or compressed view.** A 0 at one end and the
  manufacturing length at the other is the most inviting anchor on a sheet with
  no stated scale, and on a shortened view it is simply a different number. It
  is not a near miss to be weighed against other evidence. Produce no anchor.
- **Line endings.** This project mixes CRLF and LF on purpose. Rewriting a file
  with a plain text write converts it, and a four-line change then shows as four
  hundred. Check against HEAD before committing.
- **The front end's settings store** is `rules/admin.json`, not
  `admin/settings.json`. It holds one machine's absolute paths and must stay out
  of the repository.
