<?php
/**
 * The plugin's comment check with WordPress replaced by small stubs. Run: php check-comment-test.php
 *
 * WordPress 6.7+ applies 'pre_comment_approved' twice for one comment (wp_new_comment checks the data again after
 * its filters), so the plugin must ask the moderator once and give the same answer the second time.
 */
define( 'ABSPATH', __DIR__ . '/' );

$GLOBALS['calls']   = array();      // bodies the plugin sent to the moderator
$GLOBALS['answers'] = array();      // queued moderator answers: array( code, body )
$GLOBALS['meta']    = array();      // comment meta the plugin added

class WP_Error {
	public function __construct( public string $code = '', public string $message = '', public $data = null ) {}
}
function add_filter( ...$args ): void {}
function add_action( ...$args ): void {}
function current_user_can( string $cap ): bool { return false; }
function get_option( string $name, $default = '' ) {
	return array( 'ai_moderator_url' => 'http://moderator.test', 'ai_moderator_key' => 'site-key' )[ $name ] ?? $default;
}
function wp_json_encode( $data ) { return json_encode( $data ); }
function wp_unslash( $value ) { return is_string( $value ) ? stripslashes( $value ) : $value; }
function esc_html( $text ) { return htmlspecialchars( (string) $text, ENT_QUOTES ); }
function is_wp_error( $thing ): bool { return $thing instanceof WP_Error; }
function wp_remote_post( string $url, array $args ) {
	$GLOBALS['calls'][] = json_decode( $args['body'], true );
	$answer             = array_shift( $GLOBALS['answers'] ) ?? array( 500, '' );
	return array( 'response' => array( 'code' => $answer[0] ), 'body' => $answer[1] );
}
function wp_remote_retrieve_response_code( $response ) { return $response['response']['code']; }
function wp_remote_retrieve_body( $response ) { return $response['body']; }
function add_comment_meta( int $id, string $key, $value, bool $unique = false ): void {
	$GLOBALS['meta'][ $id ][ $key ] = $value;
}

require __DIR__ . '/../ai-comment-moderator/ai-comment-moderator.php';

$fail = 0;
function check( string $name, bool $ok ): void {
	global $fail;
	echo ( $ok ? 'PASS ' : 'FAIL ' ) . $name . PHP_EOL;
	$fail += $ok ? 0 : 1;
}
function verdict( int $id, string $status ): array {
	return array( 200, json_encode( array( 'id' => $id, 'status' => $status, 'reason' => 'r' ) ) );
}
function comment( string $content, int $post = 1, string $email = 'm@example.test' ): array {
	return array( 'comment_author' => 'Maria', 'comment_author_email' => $email, 'comment_content' => $content,
		'comment_post_ID' => $post, 'comment_parent' => 0 );
}
/**
 * What wp_new_comment does with slashed data: the filter, WordPress's own filters (which may change the text, e.g.
 * kses removing a tag), the same filter again, then comment_post.
 */
function new_comment( array $data, int $wp_id, ?callable $filters = null ) {
	$data  = array_map( fn( $v ) => is_string( $v ) ? addslashes( $v ) : $v, $data );
	$first = AI_Comment_Moderator::check_comment( 0, $data );
	if ( is_wp_error( $first ) ) {
		return $first;
	}
	if ( $filters ) {
		$data = $filters( $data );
	}
	$second = AI_Comment_Moderator::check_comment( $first, $data );
	AI_Comment_Moderator::remember_id( $wp_id );
	return $second;
}

// 1. A pending comment: one moderator call, the same answer twice, its id kept with the comment.
$GLOBALS['answers'] = array( verdict( 41, 'NEEDS_REVIEW' ), verdict( 42, 'NEEDS_REVIEW' ) );
$result             = new_comment( comment( 'A harsh but fair comment.' ), 7 );
check( 'pending: one call to the moderator', 1 === count( $GLOBALS['calls'] ) );
check( 'pending: held', 0 === $result );
check( 'pending: the first answer\'s id is kept', 41 === ( $GLOBALS['meta'][7]['_ai_moderator_id'] ?? null ) );

// 2. An approved comment: one call, published.
$GLOBALS['calls']   = array();
$GLOBALS['answers'] = array( verdict( 43, 'APPROVED' ), verdict( 44, 'REJECTED' ) );
$result             = new_comment( comment( 'Thanks, great post.' ), 8 );
check( 'approved: one call to the moderator', 1 === count( $GLOBALS['calls'] ) );
check( 'approved: published', 1 === $result );

// 3. A different comment asks again.
$GLOBALS['calls']   = array();
$GLOBALS['answers'] = array( verdict( 45, 'APPROVED' ) );
new_comment( comment( 'Another comment.' ), 9 );
check( 'another comment: asked again', 1 === count( $GLOBALS['calls'] ) );

// 4. The same text on another post is another comment.
$GLOBALS['calls']   = array();
$GLOBALS['answers'] = array( verdict( 46, 'APPROVED' ) );
new_comment( comment( 'Another comment.', 2 ), 10 );
check( 'same text, other post: asked again', 1 === count( $GLOBALS['calls'] ) );

// 5. Moderator down: held as pending, no id kept.
$GLOBALS['calls']   = array();
$GLOBALS['answers'] = array( array( 503, '' ), array( 503, '' ) );
$result             = new_comment( comment( 'While it is down.' ), 11 );
check( 'down: held', 0 === $result );
check( 'down: no moderator id kept', ! isset( $GLOBALS['meta'][11] ) );

// 6. Rejected: refused with the reason after one call.
$GLOBALS['calls']   = array();
$GLOBALS['answers'] = array( verdict( 0, 'REJECTED' ) );
$result             = new_comment( comment( 'Something rejected.' ), 12 );
check( 'rejected: refused', is_wp_error( $result ) && 'ai_moderator_rejected' === $result->code );
check( 'rejected: one call', 1 === count( $GLOBALS['calls'] ) );

// 7. A refusal is not kept: the next comment from the same visitor on the same post is asked about.
$GLOBALS['calls']   = array();
$GLOBALS['answers'] = array( verdict( 47, 'APPROVED' ) );
new_comment( comment( 'A better second try.' ), 13 );
check( 'after a refusal: asked again', 1 === count( $GLOBALS['calls'] ) );

// 8. WordPress's filters change the text between the two checks (kses removes a tag): still one call.
$GLOBALS['calls']   = array();
$GLOBALS['answers'] = array( verdict( 48, 'NEEDS_REVIEW' ), verdict( 49, 'NEEDS_REVIEW' ) );
$result             = new_comment( comment( 'Hi <script>x</script> there', 3 ), 14,
	fn( $d ) => array_merge( $d, array( 'comment_content' => 'Hi  there' ) ) );
check( 'text changed by filters: one call', 1 === count( $GLOBALS['calls'] ) );
check( 'text changed by filters: the first answer\'s id is kept', 48 === ( $GLOBALS['meta'][14]['_ai_moderator_id'] ?? null ) );

// 9. The same visitor's next comment on the same post, after the first was saved, is asked about again.
$GLOBALS['calls']   = array();
$GLOBALS['answers'] = array( verdict( 50, 'APPROVED' ) );
new_comment( comment( 'And one more thing.', 3 ), 15 );
check( 'next comment after a save: asked again', 1 === count( $GLOBALS['calls'] ) );

// 10. The moderator gets the text as written, not WordPress's slashed copy.
$GLOBALS['calls']   = array();
$GLOBALS['answers'] = array( verdict( 51, 'APPROVED' ) );
$data               = comment( 'I don\'t agree, "really".', 4 );
$data['comment_author'] = "O'Brien";
new_comment( $data, 16 );
check( 'sent content unslashed', 'I don\'t agree, "really".' === ( $GLOBALS['calls'][0]['content'] ?? null ) );
check( 'sent author unslashed', "O'Brien" === ( $GLOBALS['calls'][0]['author'] ?? null ) );

exit( $fail ? 1 : 0 );
