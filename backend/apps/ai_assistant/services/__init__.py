"""OCR and AI service layer.

Every engine reports honestly whether it is available. Nothing here invents
text: if an engine is missing or fails, callers get a clear status and the
user enters the information by hand.
"""
