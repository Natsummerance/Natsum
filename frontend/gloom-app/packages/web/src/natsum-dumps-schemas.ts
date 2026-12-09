// Generated using the original Dumps Schemastery toJSON() implementation.
export const schemas = {
  "agent-loop": {
    "uid": 4,
    "refs": {
      "3": {
        "type": "number",
        "meta": {}
      },
      "4": {
        "type": "object",
        "meta": {
          "default": {}
        },
        "dict": {
          "maxParallelToolCalls": 3
        }
      }
    }
  },
  "subagent": {
    "uid": 7,
    "refs": {
      "5": {
        "type": "number",
        "meta": {}
      },
      "6": {
        "type": "number",
        "meta": {}
      },
      "7": {
        "type": "object",
        "meta": {
          "default": {}
        },
        "dict": {
          "maxDepth": 5,
          "maxActiveSubagents": 6
        }
      }
    }
  },
  "bash-sandbox": {
    "uid": 10,
    "refs": {
      "8": {
        "type": "number",
        "meta": {}
      },
      "9": {
        "type": "number",
        "meta": {}
      },
      "10": {
        "type": "object",
        "meta": {
          "default": {}
        },
        "dict": {
          "timeoutMs": 8,
          "maxOutputBytes": 9
        }
      }
    }
  },
  "subagent-model-selection-settings": {
    "uid": 13,
    "refs": {
      "0": {
        "type": "string",
        "meta": {}
      },
      "1": {
        "type": "string",
        "meta": {}
      },
      "2": {
        "type": "object",
        "meta": {
          "default": {}
        },
        "dict": {
          "provider": 0,
          "model": 1
        }
      },
      "11": {
        "type": "boolean",
        "meta": {}
      },
      "12": {
        "type": "array",
        "meta": {
          "default": []
        },
        "inner": 2
      },
      "13": {
        "type": "object",
        "meta": {
          "default": {}
        },
        "dict": {
          "enabled": 11,
          "allowedModels": 12,
          "defaultModel": 2
        }
      }
    }
  }
} as const;
