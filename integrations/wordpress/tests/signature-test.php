<?php
/**
 * The plugin's signature check on the vector the Python tests sign (tests/test_client_api.py). Run: php signature-test.php
 */
define( 'AI_MODERATOR_TESTING', true );
require __DIR__ . '/../ai-comment-moderator/signature.php';

$v    = json_decode( file_get_contents( __DIR__ . '/signature-vector.json' ), true );
$now  = (int) $v['timestamp'] + 10;
$fail = 0;

function check( string $name, bool $ok ): void {
	global $fail;
	echo ( $ok ? 'PASS ' : 'FAIL ' ) . $name . PHP_EOL;
	$fail += $ok ? 0 : 1;
}

check( 'valid signature', ai_moderator_signature_ok( $v['key'], $v['timestamp'], $v['body'], $v['signature'], $now ) );
check( 'changed body refused', ! ai_moderator_signature_ok( $v['key'], $v['timestamp'], $v['body'] . ' ', $v['signature'], $now ) );
check( 'other key refused', ! ai_moderator_signature_ok( 'another-key-123456', $v['timestamp'], $v['body'], $v['signature'], $now ) );
check( 'old timestamp refused', ! ai_moderator_signature_ok( $v['key'], $v['timestamp'], $v['body'], $v['signature'], $now + 400 ) );
check( 'empty key refused', ! ai_moderator_signature_ok( '', $v['timestamp'], $v['body'], $v['signature'], $now ) );
check( 'non-numeric timestamp refused', ! ai_moderator_signature_ok( $v['key'], 'x', $v['body'], $v['signature'], $now ) );
check( 'APPROVED approves', 'approve' === ai_moderator_wp_action( 'APPROVED' ) );
check( 'REJECTED trashes', 'trash' === ai_moderator_wp_action( 'REJECTED' ) );
check( 'DELETED deletes', 'delete' === ai_moderator_wp_action( 'DELETED' ) );
check( 'unknown status ignored', null === ai_moderator_wp_action( 'PUBLISH' ) );
check( 'first decision applied', ai_moderator_is_newer( 12, 0 ) );
check( 'later decision applied', ai_moderator_is_newer( 15, 12 ) );
check( 'replayed decision refused', ! ai_moderator_is_newer( 12, 12 ) );
check( 'older decision refused', ! ai_moderator_is_newer( 11, 15 ) );
check( 'missing event id refused', ! ai_moderator_is_newer( 0, 0 ) );

exit( $fail ? 1 : 0 );
