"""
Secure Join implementation using SPU + ABY3.

Input:
    left_ids
    left_groups
    left_valid
    right_ids
    right_amounts
    right_valid

Output:
    JoinBatch(group_key, amount_cent, valid)

All inputs and outputs are secret-shared in the MPC execution.
"""

from typing import NamedTuple


class JoinBatch(NamedTuple):
    group_key: object
    amount_cent: object
    valid: object


def secure_join_kernel(
    left_ids,
    left_groups,
    left_valid,
    right_ids,
    right_amounts,
    right_valid,
):
    """
    Fixed-capacity secure inner join.

    Output capacity = N * M.
    """
    import jax.numpy as jnp

    n = left_ids.shape[0]
    m = right_ids.shape[0]

    # Secure matching condition
    valid = (
    (left_ids[:, None] == right_ids[None, :])
    & (left_valid[:, None] != 0)
    & (right_valid[None, :] != 0)
)

    # Expand left group keys and right amounts
    group_key = jnp.broadcast_to(
        left_groups[:, None], (n, m)
    )

    amount_cent = jnp.broadcast_to(
        right_amounts[None, :], (n, m)
    )

    # Mask invalid slots
    group_key = jnp.where(valid, group_key, 0)
    amount_cent = jnp.where(valid, amount_cent, 0)

    return JoinBatch(
        group_key.reshape((n * m,)),
        amount_cent.reshape((n * m,)),
        valid.reshape((n * m,)).astype(jnp.int32),
    )
