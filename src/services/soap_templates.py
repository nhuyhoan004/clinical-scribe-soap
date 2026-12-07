"""Compatibility exports for the canonical SOAP template registry.

New code should import from :mod:`src.soap.template`. This module deliberately
contains no independent schema or loader.
"""

from src.soap.template import (
    DEFAULT_FEW_SHOT_DIRECTORY,
    DEFAULT_TEMPLATE_DIRECTORY,
    DEFAULT_TEMPLATE_ID,
    SOAP_SECTION_CODES,
    SOAP_SECTION_ORDER,
    FewShotExample,
    FewShotMetadata,
    SOAPFewShotError,
    SOAPFewShotRegistry,
    SOAPSectionTemplate,
    SOAPTemplate,
    SOAPTemplateError,
    SOAPTemplateRegistry,
)

SoapSection = SOAPSectionTemplate
SoapTemplate = SOAPTemplate
SoapTemplateError = SOAPTemplateError
SoapTemplateRegistry = SOAPTemplateRegistry

__all__ = [
    "DEFAULT_FEW_SHOT_DIRECTORY",
    "DEFAULT_TEMPLATE_DIRECTORY",
    "DEFAULT_TEMPLATE_ID",
    "FewShotExample",
    "FewShotMetadata",
    "SOAPFewShotError",
    "SOAPFewShotRegistry",
    "SOAP_SECTION_CODES",
    "SOAP_SECTION_ORDER",
    "SOAPSectionTemplate",
    "SOAPTemplate",
    "SOAPTemplateError",
    "SOAPTemplateRegistry",
    "SoapSection",
    "SoapTemplate",
    "SoapTemplateError",
    "SoapTemplateRegistry",
]
