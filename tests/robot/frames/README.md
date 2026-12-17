# Photos of real line tracks, used by the Figure-8 tests

Neither photo was taken from the robot, and neither shows the course track. The tests cut
camera-sized views out of them, so the pixels are real but the viewpoint is not.

<table>
  <tr><th>File</th><th>Source</th><th>Author and license</th><th>Change</th></tr>
  <tr><td><code>loop-track.jpg</code></td><td><a href="https://commons.wikimedia.org/wiki/File:Mbot2SeguiLineaPista.jpg">Mbot2SeguiLineaPista.jpg</a></td><td>Mattruffoni, <a href="https://creativecommons.org/licenses/by-sa/4.0/">CC BY-SA 4.0</a></td><td>Scaled down</td></tr>
  <tr><td><code>pen-track.jpg</code></td><td><a href="https://commons.wikimedia.org/wiki/File:Track_Design_for_line_following_robot.JPG">Track Design for line following robot.JPG</a></td><td>Gsparr86, <a href="https://creativecommons.org/licenses/by-sa/4.0/">CC BY-SA 4.0</a></td><td>Scaled down and cropped</td></tr>
</table>

Both files stay under CC BY-SA 4.0.

## items/ (go-to-item policy tests)

<table>
  <tr><th>File</th><th>Shows</th><th>Source</th></tr>
  <tr><td><code>frame-1.jpg</code> to <code>frame-5.jpg</code></td><td>Five frames, one per second, of paper and cardboard on a floor. Frame 1 holds no item.</td><td>Raw frames from a phone camera (DroidCam), saved by the camera-guess tool, run 20261217-203752. No boxes are drawn on them.</td></tr>
</table>

The frames hold no cup, bottle or sports ball, so the replay tests check timing and the detector's
output shape here, not a cup's position. The earlier annotated copies of a mug, a spray can and a
laptop were replaced by these frames.
