NI184 template
==============

Source: https://www.nibtt.net/NI_Forms/NI184.pdf
Retrieved 14 December 2026 (Trinidad and Tobago).

Official blank NIB form. The single page is normalized to landscape Legal
(1008 x 612 points), retaining the original vector content. Base64 encoding
allows the template to travel through the text-based repository connector.
It is decoded locally at report generation; no network request is made.

SHA-256 of decoded normalized PDF: cf8c811ae27fc1ab9d1fe132dedff4480830cd3c0a60187dc2d991a5c1c267ab

TT Payroll fills the form for review and signature; it does not submit it,
sign on behalf of an employer, or certify payment. Original template notices
and fields remain visible.

## Original IRD TD4 AcroForm

`td4.pdf` is the original, unmodified download from
https://www.ird.gov.tt/Media/Default/IRDForms/PAYE/F-TD4_Supplementary--.pdf
retrieved 14 December 2026 (Trinidad and Tobago time).

The renderer fills the existing 27 widgets. It preserves the original static
page contents and Ministry artwork, including the header, logo and labels.
Editable exports update values and their appearance streams. Print exports
place those values on the original page and remove editable widgets. No
employer stamp or initials are fabricated.

Printing guidance:
https://www.ird.gov.tt/PAYE/AnnualReturn/Guide/printing/TD4

Supplementary CSV field order and validation:
https://www.ird.gov.tt/PAYE/AnnualReturn/Guide/file/supplemental
The published table specifies cents; the document guidelines specify whole
dollars. CSV export therefore records the selected convention and requires a
current IRD/e-Tax confirmation reference. No official portal acceptance is
claimed by automated file generation.

This release prepares employment Income certificates. Pension/severance
certificates and their separate annual allocations are not included yet.

Original TD4 SHA256: `207f45370ede9a34cfa4b0e081359db4bf7046ccee74df34205fb87154575e48`

## Original NIB NI187

`ni187.pdf` is the unmodified two-page NIB form downloaded from
https://www.nibtt.net/NI_Forms/NI%20187.pdf on 14 December 2026.

TT Payroll overlays employer details and verified contribution totals on the
original Letter pages. Section F is completed for multi-month summaries.
Payment, signature, declaration date, stamp and official-use areas stay blank.
No NIB remittance or acceptance is asserted. Original bytes SHA256: `a47633bc67cf2ce521cf5145aab14bb4cdd0a10bcab31a12c516cbf33eb1cbbd`.
