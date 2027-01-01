"""The bus companies that run our trips."""

from rideline.models import Operator

OPERATORS = {
    operator.id: operator
    for operator in (
        Operator("OP-000", "Training Coaches"),
        Operator("OP-101", "NorthStar Coaches"),
        Operator("OP-102", "Coastline Travel"),
        Operator("OP-103", "Valley Express"),
    )
}
