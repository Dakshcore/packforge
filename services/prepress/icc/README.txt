Press ICC profiles are not committed: their licence does not allow redistribution.

Place these files here before building the image (free download from eci.org):
  ISOcoated_v2_300_eci.icc        (FOGRA39, used by generic-fogra39 and capital-cartons)
  PSO_Uncoated_ISO12647_eci.icc   (used by sabarmati-flexo)

When a profile file is missing, /pdfx refuses that profile with 503 instead of
producing a file without the right output intent. The "gs-default-cmyk" profile
uses Ghostscript's bundled CMYK profile and exists for pipeline testing only;
it is not a press standard.
