package org.humanitarian.fieldapp.ui.auth

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.humanitarian.fieldapp.core.auth.AuthRepository
import org.humanitarian.fieldapp.core.auth.CognitoException
import org.humanitarian.fieldapp.core.auth.SignInResult
import java.io.IOException

data class LoginUiState(
    val busy: Boolean = false,
    val error: String? = null,
    /** Set when Cognito asks a first-time user to choose a new password. */
    val challenge: SignInResult.NewPasswordRequired? = null,
)

class LoginViewModel(private val auth: AuthRepository) : ViewModel() {
    private val _ui = MutableStateFlow(LoginUiState())
    val ui: StateFlow<LoginUiState> = _ui.asStateFlow()

    fun signIn(username: String, password: String) = run { auth.signIn(username, password) }

    fun setNewPassword(newPassword: String) {
        val challenge = _ui.value.challenge ?: return
        run { auth.completeNewPassword(challenge, newPassword) }
    }

    private fun run(block: suspend () -> SignInResult) {
        if (_ui.value.busy) return
        _ui.update { it.copy(busy = true, error = null) }
        viewModelScope.launch {
            val next = try {
                when (val r = block()) {
                    is SignInResult.Success -> LoginUiState()
                    is SignInResult.NewPasswordRequired -> LoginUiState(challenge = r)
                }
            } catch (e: CognitoException) {
                _ui.value.copy(busy = false, error = friendly(e))
            } catch (e: IOException) {
                _ui.value.copy(busy = false, error = "No connection to the sign-in server.")
            }
            _ui.value = next
        }
    }

    private fun friendly(e: CognitoException) = when (e.type) {
        "NotAuthorizedException", "UserNotFoundException" -> "Wrong username or password."
        "InvalidPasswordException" -> "Password does not meet the policy."
        "PasswordResetRequiredException" -> "Password reset required. Contact your admin."
        "NotConfigured" -> "Server is not configured. Open Server settings."
        else -> e.message ?: "Sign-in failed."
    }
}
