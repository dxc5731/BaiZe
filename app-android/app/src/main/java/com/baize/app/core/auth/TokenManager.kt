package com.baize.app.core.auth

object TokenManager {
    private var token: String? = null

    fun save(token: String) {
        this.token = token
    }

    fun get(): String? = token

    fun clear() {
        token = null
    }
}
