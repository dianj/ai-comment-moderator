<?php
/**
 * The plugin's settings page with WordPress replaced by small stubs. Run: php settings-test.php
 *
 * The site key signs the webhooks and authenticates the site, so the page must never print it: an empty field saved
 * keeps the stored key, a new value replaces it.
 */
define( 'ABSPATH', __DIR__ . '/' );

$GLOBALS['options'] = array( 'ai_moderator_url' => 'http://moderator.test', 'ai_moderator_key' => 'secret-site-key-123456' );

function add_filter( ...$args ): void {}
function add_action( ...$args ): void {}
function get_option( string $name, $default = '' ) { return $GLOBALS['options'][ $name ] ?? $default; }
function esc_attr( $text ) { return htmlspecialchars( (string) $text, ENT_QUOTES ); }
function esc_html( $text ) { return htmlspecialchars( (string) $text, ENT_QUOTES ); }
function sanitize_text_field( $text ) { return trim( strip_tags( (string) $text ) ); }
function settings_fields( string $group ): void {}
function submit_button(): void { echo '<input type="submit">'; }
function rest_url( string $path ): string { return 'http://blog.test/?rest_route=/' . $path; }

require __DIR__ . '/../ai-comment-moderator/ai-comment-moderator.php';

$fail = 0;
function check( string $name, bool $ok ): void {
	global $fail;
	echo ( $ok ? 'PASS ' : 'FAIL ' ) . $name . PHP_EOL;
	$fail += $ok ? 0 : 1;
}

// 1. The page does not print the stored key, but says one is saved.
ob_start();
AI_Comment_Moderator::settings_page();
$page = ob_get_clean();
check( 'page: the key is not in the HTML', ! str_contains( $page, 'secret-site-key-123456' ) );
check( 'page: the key field is empty', 1 === preg_match( '/id="ai_moderator_key"[^>]*value=""/', $page ) );
check( 'page: says a key is saved', str_contains( $page, 'leave empty to keep it' ) );
check( 'page: the URL is still shown', str_contains( $page, 'http://moderator.test' ) );

// 2. Saving: an empty field keeps the stored key, a new value replaces it (sanitized).
check( 'save: empty keeps the key', 'secret-site-key-123456' === AI_Comment_Moderator::sanitize_key( '' ) );
check( 'save: spaces keep the key', 'secret-site-key-123456' === AI_Comment_Moderator::sanitize_key( '   ' ) );
check( 'save: a new key replaces it', 'new-key-abcdef-7890' === AI_Comment_Moderator::sanitize_key( ' new-key-abcdef-7890 ' ) );

// 3. No key saved yet: the page asks for one.
$GLOBALS['options']['ai_moderator_key'] = '';
ob_start();
AI_Comment_Moderator::settings_page();
$page = ob_get_clean();
check( 'no key: the page does not say one is saved', ! str_contains( $page, 'leave empty to keep it' ) );
check( 'no key: empty stays empty', '' === AI_Comment_Moderator::sanitize_key( '' ) );

echo $fail ? "$fail failed" . PHP_EOL : 'all passed' . PHP_EOL;
exit( $fail ? 1 : 0 );
