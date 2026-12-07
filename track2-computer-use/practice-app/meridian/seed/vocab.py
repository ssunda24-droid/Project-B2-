"""Fixed vocabulary for the seed generator: fictional industrial parts, tickets, reasons."""

from __future__ import annotations

COMPANY_SUFFIXES = [
    "Fabrication",
    "Controls",
    "Refining Services",
    "Process Systems",
    "Automation LLC",
    "Packaging Co",
    "Water District",
    "Foods",
    "Marine",
    "Aerospace Components",
]

CANADA_PROVINCES = ["ON", "QC", "AB", "BC", "MB"]
LATAM_STATES = ["Nuevo Leon", "Jalisco", "Queretaro", "Sao Paulo", "Antioquia"]
LATAM_COUNTRIES = ["Mexico", "Mexico", "Mexico", "Brazil", "Colombia"]

CONTACT_TITLES = [
    "Purchasing Manager",
    "Buyer",
    "Plant Manager",
    "Controls Engineer",
    "Procurement Lead",
    "Maintenance Lead",
    "Operations Manager",
    "Facilities Director",
    "Reliability Engineer",
    "Instrument Technician",
    "Accounts Payable",
    "Project Engineer",
]

HOLD_REASONS = ["Past due invoices", "Credit review", "Disputed invoice", "Compliance check"]
ORDER_HOLD_REASONS = ["Credit hold", "Awaiting PO", "Pricing review", "Customer request"]
CANCEL_REASONS = ["Customer request", "Duplicate order", "Part unavailable", "Pricing dispute"]
VOID_REASONS = ["Duplicate", "Wrong customer", "Pricing error", "Re-issued"]

SHIPPING_LABELS = ["Main Plant", "North Yard", "Warehouse B", "Dock 4", "Remote Site"]
BILLING_LABELS = ["Accounts Payable", "Head Office", "Finance"]
VARIANTS = ["", " (Rev B)", " (SS)", " (Ex)"]

# category code -> (part_no prefix, [(noun, [specs])], price range, default uom)
PART_GRID: dict[str, tuple[str, list[tuple[str, list[str]]], tuple[float, float], str]] = {
    "PRES": (
        "PT",
        [
            (
                "Pressure Transmitter",
                ["0-30 psi", "0-150 psi", "0-300 psi", "0-1000 psi", "0-3000 psi"],
            ),
            ("Differential Pressure Transmitter", ["0-10 inH2O", "0-100 inH2O", "0-25 psid"]),
            ("Pressure Switch", ["5-50 psi", "20-200 psi", "SPDT 100 psi"]),
            ("Pressure Gauge", ["2.5 in 0-60 psi", "4 in 0-160 psi", "4 in 0-600 psi"]),
        ],
        (85.0, 1450.0),
        "EA",
    ),
    "TEMP": (
        "TT",
        [
            ("Thermocouple Type K", ["6 in", "18 in", "24 in", "36 in"]),
            ("Thermocouple Type J", ["12 in", "18 in", "24 in"]),
            ("RTD Pt100", ["3-wire 6 in", "4-wire 12 in", "3-wire 18 in"]),
            ("Temperature Transmitter", ["Head Mount", "DIN Rail", "Field Mount"]),
            ("Thermowell", ["316SS 4 in", "316SS 6 in", "316SS 10 in"]),
        ],
        (24.0, 620.0),
        "EA",
    ),
    "FLOW": (
        "FM",
        [
            ("Flow Meter", ["DN25 Flanged", "DN40 Flanged", "DN80 Flanged", "DN100 Flanged"]),
            ("Turbine Flow Meter", ["1/2 in NPT", "1 in NPT", "2 in NPT"]),
            ("Flow Switch", ["1 in Paddle", "2 in Paddle", "Thermal 1/2 in"]),
            ("Rotameter", ["0-10 GPM", "0-50 GPM", "0-100 SCFH"]),
        ],
        (140.0, 4200.0),
        "EA",
    ),
    "GAS": (
        "GD",
        [
            (
                "Gas Detector",
                ["H2S Fixed Mount", "CO Fixed Mount", "O2 Fixed Mount", "Propane Fixed Mount"],
            ),
            ("Portable Gas Monitor", ["4-Gas", "Single Gas H2S", "Single Gas CO"]),
            ("Gas Sensor Cartridge", ["Methane", "H2S", "CO", "O2"]),
        ],
        (95.0, 1650.0),
        "EA",
    ),
    "RELAY": (
        "RM",
        [
            ("Relay Module", ["24 VDC 2-channel", "24 VDC 8-channel", "120 VAC 4-channel"]),
            ("Digital Input Module", ["16-point 24 VDC", "32-point 24 VDC"]),
            ("Analog Output Module", ["4-channel 4-20 mA", "8-channel 4-20 mA"]),
            ("Safety Relay", ["Dual Channel", "Single Channel Delay"]),
        ],
        (48.0, 890.0),
        "EA",
    ),
    "VALVE": (
        "VL",
        [
            ("Solenoid Valve", ["1/4 in NPT 24 VDC", "3/4 in NPT 24 VDC", "1 in NPT 120 VAC"]),
            ("Ball Valve", ["1/2 in Brass", "1 in 316SS", "2 in 316SS"]),
            ("Pneumatic Actuator", ["Spring Return 50 Nm", "Double Acting 100 Nm"]),
            ("Control Valve", ["1 in Globe", "2 in Globe", "3 in Butterfly"]),
        ],
        (60.0, 3900.0),
        "EA",
    ),
    "PWR": (
        "PS",
        [
            (
                "Power Supply",
                [
                    "24 VDC 2.5 A DIN Rail",
                    "24 VDC 5 A DIN Rail",
                    "24 VDC 20 A DIN Rail",
                    "12 VDC 5 A",
                ],
            ),
            ("UPS Module", ["24 VDC 10 A", "24 VDC 20 A"]),
            ("Redundancy Module", ["24 VDC 20 A", "24 VDC 40 A"]),
        ],
        (95.0, 1100.0),
        "EA",
    ),
    "CABLE": (
        "CB",
        [
            (
                "Control Cable",
                [
                    "16 AWG 2-conductor",
                    "18 AWG 2-conductor",
                    "14 AWG 4-conductor",
                    "22 AWG 12-conductor",
                ],
            ),
            (
                "Instrument Cable",
                ["16 AWG 1-pair Shielded", "18 AWG 2-pair Shielded", "20 AWG 4-pair Shielded"],
            ),
            ("Thermocouple Extension Wire", ["Type K 20 AWG", "Type J 20 AWG"]),
        ],
        (0.65, 6.5),
        "FT",
    ),
    "CONN": (
        "CN",
        [
            ("M12 Connector", ["4-pin Male", "4-pin Female", "5-pin Male", "8-pin Female"]),
            ("Terminal Block", ["2.5 mm Grey", "4 mm Grey", "6 mm Ground"]),
            ("Cable Gland", ["M20 Nickel", "M25 Nickel", "1/2 in NPT SS"]),
            ("Junction Box", ["4x4 in NEMA 4", "6x6 in NEMA 4X", "8x8 in NEMA 4X"]),
        ],
        (2.5, 260.0),
        "EA",
    ),
    "CALIB": (
        "CK",
        [
            ("Calibration Kit", ["Pressure 0-300 psi", "Temperature Dry Block", "Loop Calibrator"]),
            ("Reference Gas Cylinder", ["Methane 2.5%", "H2S 25 ppm", "CO 100 ppm"]),
            ("Calibration Solvent", ["500 mL", "1 L"]),
            ("Test Gauge", ["0-100 psi 0.25%", "0-1000 psi 0.25%"]),
        ],
        (45.0, 1900.0),
        "KIT",
    ),
}

UOM_BY_CATEGORY = {
    "CABLE": ["FT", "FT", "FT", "BOX"],
    "CONN": ["EA", "EA", "PK", "BOX"],
    "CALIB": ["KIT", "KIT", "EA"],
}

TICKET_SUMMARIES = [
    "{part} reading erratic",
    "{part} alarm will not clear",
    "{part} intermittent fault",
    "{part} calibration due",
    "{part} failed self-test",
    "{part} communication loss to DCS",
    "{part} enclosure water ingress",
    "{part} replacement requested",
    "Loop check for {part}",
    "Wiring fault at {part}",
    "Spare {part} needed for outage",
    "{part} drifting after power cycle",
]
TICKET_SUMMARIES_NOPART = [
    "Pump station telemetry dropout",
    "Control panel fan noise",
    "Request for wiring diagram",
    "Site survey for new install",
    "Annual calibration visit",
    "Panel HMI unresponsive",
    "Grounding issue at MCC",
    "Alarm flood after storm",
]
TICKET_DESCRIPTIONS = [
    "Operator reports the issue started after the last shift change. No maintenance performed recently.",
    "Fault is intermittent; occurs roughly twice per shift. Photos of the panel attached to the email.",
    "Customer requests a technician visit within 48 hours. Site requires safety orientation.",
    "Replacement part may be needed; please confirm stock before dispatch.",
    "Issue observed during routine inspection. No production impact yet.",
    "Escalated by plant manager. Production line is down until resolved.",
]
NOTE_BODIES = [
    "Called the site contact and confirmed the symptoms.",
    "Scheduled a technician visit for next week.",
    "Waiting on customer to confirm site access.",
    "Checked loop wiring; no fault found on first pass.",
    "Part ordered from stock. Will install on arrival.",
    "Customer confirmed the fix is holding after 24 h.",
    "Sent updated drawing pack to the site contact.",
    "Reproduced the fault with the bench unit.",
    "Reviewed with engineering; recommend firmware update.",
    "Left voicemail for the site contact.",
]
RESOLUTIONS = [
    "Replaced the faulty unit and verified operation.",
    "Recalibrated and returned to service.",
    "Corrected loose terminal; loop verified.",
    "Firmware updated; alarm cleared.",
    "Sent drawing pack.",
    "Installed spare from stock; old unit returned for RMA.",
]
