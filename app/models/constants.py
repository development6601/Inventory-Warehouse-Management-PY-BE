class RoleCode:
    ADMIN = "ADMIN"
    MANAGER = "MANAGER"
    STAFF = "STAFF"


class RoleName:
    ADMIN = "Admin"
    MANAGER = "Manager"
    STAFF = "Staff"


class InventoryTransactionType:
    """Module 5 transaction types (PDF)."""

    IN = "IN"
    OUT = "OUT"
    ADJUSTMENT = "ADJUSTMENT"
    TRANSFER = "TRANSFER"

    ALL: tuple[str, ...] = (IN, OUT, ADJUSTMENT, TRANSFER)


class TransferDirection:
    """Direction of a TRANSFER leg relative to warehouse_id on the row."""

    OUT = "OUT"
    IN = "IN"

    ALL: tuple[str, ...] = (OUT, IN)


class AlertStatus:
    """Module 6 low-stock alert lifecycle."""

    ACTIVE = "ACTIVE"
    RESOLVED = "RESOLVED"

    ALL: tuple[str, ...] = (ACTIVE, RESOLVED)


class UnitCode:
    """Fixed product units — source of truth in code (not a DB table)."""

    G = "G"
    KG = "KG"
    L = "L"
    UNIT = "UNIT"

    ALL: tuple[str, ...] = (G, KG, L, UNIT)

    NAMES: dict[str, str] = {
        G: "Gram",
        KG: "Kilogram",
        L: "Liter",
        UNIT: "Number",
    }

    LABELS: dict[str, str] = {
        G: "Gram (g)",
        KG: "Kilogram (kg)",
        L: "Liter (L)",
        UNIT: "Number (unit)",
    }

    ABBREVIATIONS: dict[str, str] = {
        G: "g",
        KG: "kg",
        L: "L",
        UNIT: "unit",
    }
