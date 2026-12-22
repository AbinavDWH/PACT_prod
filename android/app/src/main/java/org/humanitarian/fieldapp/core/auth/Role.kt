package org.humanitarian.fieldapp.core.auth

/** The five Cognito groups (infra/stacks/core.yaml). */
enum class Role(val group: String) {
    ADMIN("admin"),
    DISPATCHER("dispatcher"),
    PROVIDER("provider"),
    FIELD("field"),
    VOLUNTEER_GW("volunteer_gw");

    companion object {
        fun fromGroup(group: String): Role? = entries.firstOrNull { it.group == group.trim().lowercase() }
    }
}
