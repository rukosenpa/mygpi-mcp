"""Static wizardState blobs captured from the live portal (no personal data)."""

# Stomatology edit flow, captured at summary/summary (POST /compensation, product=2).
STOMATOLOGY_EDIT = {
    "stepHistory": [
        {
            "stepName": "recipient",
            "stepValue": {
                "subStepName": "recipient",
                "state": "set"
            }
        },
        {
            "stepName": "recipient",
            "stepValue": {
                "subStepName": "recipient-bank-accaount",
                "state": "set"
            }
        },
        {
            "stepName": "summary",
            "stepValue": {
                "subStepName": "summary",
                "state": "set"
            }
        }
    ],
    "root": "compensation",
    "stepOrder": {
        "policies/policies": {
            "next": "policies/holderInfo"
        },
        "policies/holderInfo": {
            "next": "quick-compensation/file-upload"
        },
        "quick-compensation/file-upload": {
            "prev": "policies/holderInfo",
            "next": "recipient/recipient"
        },
        "recipient/recipient": {
            "prev": "quick-compensation/file-upload",
            "next": "recipient/recipient-bank-accaount"
        },
        "recipient/recipient-bank-accaount": {
            "prev": "recipient/recipient",
            "next": "summary/summary"
        },
        "summary/summary": {
            "prev": "recipient/recipient-bank-accaount"
        }
    },
    "stepNames": {
        "policies/policies": {
            "stepName": "policies",
            "subStepName": "policies"
        },
        "policies/holderInfo": {
            "stepName": "policies",
            "subStepName": "holderInfo"
        },
        "quick-compensation/file-upload": {
            "stepName": "quick-compensation",
            "subStepName": "file-upload"
        },
        "recipient/recipient": {
            "stepName": "recipient",
            "subStepName": "recipient"
        },
        "recipient/recipient-bank-accaount": {
            "stepName": "recipient",
            "subStepName": "recipient-bank-accaount"
        },
        "recipient/recipient-bank-card": {
            "stepName": "recipient",
            "subStepName": "recipient-bank-card"
        },
        "summary/summary": {
            "stepName": "summary",
            "subStepName": "summary"
        }
    },
    "stepPaths": {
        "policies/policies": [
            "stomatology",
            "policies"
        ],
        "policies/holderInfo": [
            "stomatology",
            "holderInfo"
        ],
        "quick-compensation/file-upload": [
            "stomatology",
            "file-upload"
        ],
        "recipient/recipient": [
            "stomatology",
            "recipient"
        ],
        "recipient/recipient-bank-accaount": [
            "stomatology",
            "recipient-bank-accaount"
        ],
        "recipient/recipient-bank-card": [
            "stomatology",
            "recipient-bank-card"
        ],
        "summary/summary": [
            "stomatology",
            "summary"
        ]
    },
    "stepTitle": "WIZARD.PRODUCTS.STOMATOLOGYCOMPENSATION.STEPS.SUMMARY.TITLE",
    "currentStep": "summary/summary",
    "currentStepName": "summary",
    "currentSubStepName": "summary",
    "isFirstStep": False,
    "isLastStep": True,
    "visitedSteps": {
        "policies": {
            "policies": True,
            "holderInfo": True
        },
        "quick-compensation": {
            "file-upload": True
        },
        "recipient": {
            "recipient": True,
            "recipient-bank-accaount": True
        },
        "summary": {
            "summary": True
        }
    },
    "skippedSteps": {
        "policies": {
            "policies": True,
            "holderInfo": False
        },
        "quick-compensation": {
            "file-upload": False
        },
        "recipient": {
            "recipient": False,
            "recipient-bank-accaount": False
        },
        "summary": {
            "summary": False
        }
    }
}
