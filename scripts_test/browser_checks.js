// Run with playwright-cli against the built app. All API responses in this tab
// are synthetic, so this check needs no HDF data and never writes corrections.
async page => {
  const tab = await page.context().newPage()
  const files = ['1', '1000001', '1000002'].map((fraction, i) => ({
    name: 'frame' + i + '.hdf',
    time: '2024-11-21T18:38:06.' + fraction,
    params: {},
  }))
  const rows = [0, 2].map(i => ({ Time: files[i].time, px0: 10 + 10*i, py0: 0, px1: 0, py1: 0 }))
  // A shared CSV can cover an entirely different observation as well.
  rows.unshift({ ...rows[0], Time: '2023-01-01T12:00:00', px0: 1e19 })
  const dense = Array.from({ length: 41 }, (_, i) => ({
    name: 'dense' + i + '.hdf',
    time: '2026-05-14T18:35:' + String(i).padStart(2, '0'),
    smartProduct: 'mfs',
    params: { px0: i * 2 },
  }))
  let release
  const delayed = new Promise(resolve => { release = resolve })
  const contextRequests = []
  const contourRequests = []
  await tab.route('**/api/**', async route => {
    const request = route.request()
    const url = new URL(request.url())
    const dataRoot = decodeURIComponent(request.headers()['x-data-root'] || '/first')
    // Unsorted frequencies with repeated 50 MHz channels and a narrower second selection.
    const mhz = { 11: 60, 12: 87, 17: 18, 21: 70 }
    const channelCount = dataRoot === '/first' ? 30 : dataRoot === '/single' ? 1 : 10
    const channels = Array.from({ length: channelCount }, (_, index) => ({
      id: 'ch' + index, index, freqHz: (mhz[index] ?? 50) * 1e6, snr: index === 7 ? 1 : 50,
      peakTbK: index === 3 || channelCount === 1 ? null : (index + 1) * 1e5,
    }))
    switch (url.pathname) {
      case '/api/workspace':
        if (dataRoot === '/single') {
          return route.fulfill({ json: {
            dataRoot, outputFile: '/test.csv', files: [dense[1]], rows: [rows[0]],
          } })
        }
        if (dataRoot === '/dense') {
          const points = dense.filter((_, i) => i % 5 === 0)
            .map((f, i) => ({ ...rows[1], Time: f.time, px0: 10 * i }))
          return route.fulfill({ json: { dataRoot, outputFile: '/test.csv', files: dense, rows: [rows[0], ...points] } })
        }
        return route.fulfill({ json: { dataRoot, outputFile: '/test.csv', files, rows } })
      case '/api/channel-list':
        return route.fulfill({ json: { channels } })
      case '/api/context': {
        const filename = url.searchParams.get('filename')
        const source = url.searchParams.get('source')
        contextRequests.push([filename, source])
        if (filename === 'frame0.hdf' && source === 'lasco-c2') await delayed
        if (filename === 'frame2.hdf' && source === 'lasco-c2') {
          return route.fulfill({ status: 502, json: { detail: 'Offline' } })
        }
        const size = source === 'aia304' ? 2400 : 12000
        return route.fulfill({ json: {
          time: files.find(f => f.name === filename).time,
          image: 'data:image/svg+xml,%3Csvg xmlns="http://www.w3.org/2000/svg"/%3E',
          width: size, height: size, left: -size / 2, top: size / 2,
        } })
      }
      case '/api/contours': {
        contourRequests.push(url.searchParams.get('channels'))
        const selected = url.searchParams.get('channels').split(',').map(i => channels[Number(i)])
        const contours = selected.map(ch => ({
          channelId: ch.id, level: 200000, points: [{ x: 0, y: 0 }, { x: 50, y: 100 }],
        }))
        return route.fulfill({ json: { channels: selected, contours, solarRadiusArcsec: 972 } })
      }
      case '/api/smart-refra': {
        const { files: names, mode } = request.postDataJSON()
        const events = names.map((filename, i) => {
          const index = dense.findIndex(f => f.name === filename)
          const manual = mode === 'csv' && index % 5 === 0
          const time = dense[index].time
          const params = { Time: time, px0: manual ? index * 2 : 100 + index, py0: 0, px1: 0, py1: 0 }
          const status = manual ? 'manual' : mode === 'csv' ? 'tracked' : 'disk'
          return JSON.stringify({ done: i + 1, total: names.length,
            row: { time, filename, params, status, channels: 8, weight: .7, scatter: 50 } })
        })
        return route.fulfill({ contentType: 'application/x-ndjson', body: events.join('\n') + '\n' })
      }
      case '/api/auto-fit':
        await delayed
        return route.fulfill({ json: { px0: 999, py0: 999, px1: 999, py1: 999 } })
      default:
        return route.abort()
    }
  })
  const check = (ok, message) => { if (!ok) throw Error(message) }
  try {
    await tab.goto(page.url())
    const paths = tab.locator('.contour-svg path')
    const px = tab.locator('.param-inputs input').first()
    const indices = () => paths.evaluateAll(ps => ps.map(p => p.dataset.channel).join(','))
    await paths.first().waitFor()
    check(await indices() === '6,12,17,22,27', 'Range, SNR or cadence applied incorrectly')
    const stroke = index => tab.locator(`.contour-svg path[data-channel="${index}"]`)
      .evaluate(path => getComputedStyle(path).stroke)
    const [hr, hg, hb] = (await stroke(12)).match(/\d+/g).map(Number)
    const [lr, lg, lb] = (await stroke(17)).match(/\d+/g).map(Number)
    check(hb > Math.max(hr, hg) && lr > Math.max(lg, lb), 'Expected blue at 87 MHz and red at 18 MHz')
    const at50 = await stroke(6)
    check(await stroke(27) === at50, 'Equal frequencies must share a color')
    const guides = tab.locator('.solar-guides')
    const aligned = await guides.evaluate(group => {
      const [vertical, horizontal] = group.querySelectorAll('line')
      const circle = group.querySelector('circle')
      const value = (el, key) => el[key].baseVal.value
      const span = value(horizontal, 'x2') - value(horizontal, 'x1')
      return ['x1', 'x2'].every(key => value(vertical, key) === value(circle, 'cx'))
        && ['y1', 'y2'].every(key => value(horizontal, key) === value(circle, 'cy'))
        && Math.abs(value(circle, 'r') - 972 * span / 12000) < 0.001
        && circle.hasAttribute('stroke-dasharray')
    })
    check(aligned, 'Solar guides do not match the origin and observation radius')
    await tab.getByLabel('Draw Sun R⊙').uncheck()
    await guides.waitFor({ state: 'detached' })
    await tab.getByLabel('Draw Sun R⊙').check()
    await guides.waitFor()
    const positions = await tab.locator('.timeline-block').evaluateAll(bs => bs.map(b => b.style.left))
    check(new Set(positions).size === 3, 'Fractional observation times collapsed')
    const plot = tab.locator('.mini-plot-svg').first()
    const committed = plot.locator('circle[fill="#10b981"]')
    check(await committed.count() === 2, 'Unrelated CSV date compressed the fit series')
    const xs = await committed.evaluateAll(cs => cs.map(c => c.cx.baseVal.value))
    check(Math.abs(xs[1] - xs[0]) > 200, 'Fit series does not use the full observation range')
    check(!contextRequests.length, 'Context must be opt-in')
    const chart = tab.locator('.channel-chart')
    const start = tab.getByRole('slider', { name: 'Channel range start' })
    const end = tab.getByRole('slider', { name: 'Channel range end' })
    const limits = async () => [await start.getAttribute('aria-valuenow'), await end.getAttribute('aria-valuenow')].join()
    const point = i => chart.locator(`circle[data-channel="${i}"]`)
    check(await limits() === '6,29' && await chart.locator('circle[data-channel]').count() === 29,
      'Missing peaks must leave gaps while filtered and out-of-range channels remain visible')
    check(await point(3).count() === 0 && await point(7).count() === 1, 'Peak mask is wrong')
    check(await point(12).getAttribute('fill') === await stroke(12), 'Chart and contour frequencies differ')
    const cadence = tab.getByRole('spinbutton', { name: 'Channel cadence' })
    check((await cadence.boundingBox()).width < 80, 'Channel cadence is too wide')
    await chart.scrollIntoViewIfNeeded()
    await point(7).hover()
    await chart.getByText('Ch 7 · 50.00 MHz · 0.8 MK').waitFor()
    const dragCursor = async (cursor, target) => {
      const handle = await cursor.locator('rect').last().boundingBox()
      const sample = await point(target).boundingBox()
      const row = handle.y + handle.height / 2
      const before = contourRequests.length
      await tab.mouse.move(handle.x + handle.width / 2, row)
      await tab.mouse.down()
      await tab.mouse.move(sample.x + sample.width / 2, row, { steps: 6 })
      check(contourRequests.length === before, 'Drag preview requested contours before release')
      const done = tab.waitForResponse('**/api/contours?*')
      await tab.mouse.up()
      await done
      check(contourRequests.length === before + 1, 'Expected one contour request on release')
    }
    await dragCursor(start, 10)
    await dragCursor(end, 21)
    check(await limits() === '10,21', 'Dragging did not select the expected channels')
    await start.press('ArrowRight')
    await tab.locator('.contour-svg path[data-channel="11"]').waitFor()
    check(await limits() === '11,21' && await indices() === '11,16,21', 'Keyboard step failed')
    check(await tab.getByLabel('Data file', { exact: true }).inputValue() === files[0].name,
      'Cursor arrow key changed the observation')
    const toggle = tab.getByLabel('Load context')
    await toggle.check()
    const context = tab.locator('.solar-context image')
    await context.first().waitFor()
    check(await context.count() === 1, 'AIA waited for slow C2')
    const sky = tab.locator('.contour-svg')
    const zoomIn = tab.getByRole('button', { name: 'Zoom in contour' })
    const zoomOut = tab.getByRole('button', { name: 'Zoom out contour' })
    const resetView = tab.getByRole('button', { name: 'Reset contour view' })
    const skyScale = async () => sky.evaluate(svg => {
      const layers = [...svg.querySelectorAll('path, .solar-context image, .solar-guides circle')]
      const [first, ...others] = layers.map(el => el.getCTM())
      if (!others.every(m => m.a === first.a && m.d === first.d && m.e === first.e && m.f === first.f)) {
        throw Error('The sky layers are no longer registered')
      }
      return first.a / svg.getCTM().a
    })
    await zoomIn.click()
    check(await skyScale() === 2, 'Contour zoom did not magnify the sky layers')
    const started = tab.waitForRequest('**/api/auto-fit')
    await tab.getByRole('button', { name: 'Auto', exact: true }).click()
    await started
    await tab.getByTitle('Next file').click()
    release()
    await tab.getByLabel('Interpolate').check()
    await tab.waitForLoadState('networkidle')
    check(Math.abs(Number(await px.inputValue()) - 20) < 0.0001, 'Stale fit or bad interpolation')
    check(await indices() === '11,16,21', 'Same channel count reset the manual range')
    check(await limits() === '11,21', 'Range cursors reset between frames')
    check(await stroke(16) === at50, 'Changing frames or filtering channels recolored 50 MHz')
    const images = await context.evaluateAll(nodes => nodes.map(node =>
      ['x', 'y', 'width', 'height'].map(attr => Number(node.getAttribute(attr)))))
    check(JSON.stringify(images) === '[[-6000,-6000,12000,12000],[-1200,-1200,2400,2400]]',
      'Wrong context layer order or registration')
    const status = tab.locator('.context-status')
    check((await status.innerText()).split('18:38:06.1000001').length === 3,
      'Wrong or stale context timestamp')
    check(await skyScale() === 2, 'Changing frames lost the sky zoom')
    await sky.scrollIntoViewIfNeeded()
    const skyBox = await sky.boundingBox()
    const midX = skyBox.x + skyBox.width / 2
    const midY = skyBox.y + skyBox.height / 2
    await tab.mouse.move(midX, midY)
    await tab.mouse.down()
    await tab.mouse.move(midX + 30, midY - 20, { steps: 5 })
    await tab.mouse.up()
    const offset = await guides.locator('circle').boundingBox()
    check(Math.abs(offset.x + offset.width / 2 - midX - 30) < 1 && await skyScale() === 2,
      'Dragging did not pan the linked sky layers')
    await zoomOut.click()
    await zoomOut.click()
    check(await skyScale() === 0.5 && await zoomOut.isDisabled(), 'Cannot zoom out beyond the default field')
    await resetView.click()
    check(await skyScale() === 1 && await resetView.isDisabled(), 'Plot reset failed')
    check(contextRequests.length === 4, 'Spatial zoom refetched context')
    check(await tab.locator('.timeline-block').count() === 3
      && await tab.getByLabel('Data file', { exact: true }).inputValue() === files[1].name,
      'Spatial zoom changed the timeline or selected frame')
    await tab.getByTitle('Next file').click()
    await status.getByText(/Unavailable/).waitFor()
    await context.first().waitFor()
    check(await context.count() === 1, 'Failed C2 hid AIA or kept previous layer')
    await toggle.uncheck()
    check(await context.count() === 0, 'Disabled context stayed on screen')
    const root = tab.getByLabel('Data folder', { exact: true })
    await root.fill('/second')
    await root.press('Enter')
    await tab.locator('.contour-svg path[data-channel="2"]').waitFor()
    check(await indices() === '2,8', 'Stale contours after switching folders')
    check(await limits() === '2,9', 'Changed channel count did not reset cursors')
    await start.press('End')
    await start.press('ArrowRight')
    check(await limits() === '9,9', 'Could not select one channel or cursor crossed the other')
    await start.press('Home')
    check(await limits() === '0,9', 'Could not separate the cursors after selecting one channel')
    await point(2).click()
    check(await limits() === '2,9', 'Clicking the spectrum did not move the nearer cursor')
    await root.fill('/dense')
    await root.press('Enter')
    const track = tab.locator('.timeline-track')
    const blocks = tab.locator('.timeline-block')
    const file = tab.getByLabel('Data file', { exact: true })
    await tab.getByTitle(/dense40\.hdf/).waitFor()
    await tab.getByRole('button', { name: 'Zoom in', exact: true }).click()
    check(await blocks.count() === 21 && await committed.count() === 5, 'Zoom did not synchronize plots')
    check(await plot.locator('path').count() === 21, 'Header markers did not zoom')
    const smart = tab.locator('.smart-panel')
    await smart.locator('summary').click()
    const run = smart.getByRole('button', { name: 'Run preview' })
    const preview = smart.getByLabel('Preview', { exact: true })
    const reference = smart.getByLabel('Smart-refra reference')
    check(await reference.inputValue() === 'csv', 'Expected saved reference frames')
    await run.click()
    await smart.getByText('Save 16 new').waitFor()
    check(await track.locator('.proposed').count() === 16 && await plot.locator('rect').count() === 16,
      'Smart-refra did not respect zoom or plotted anchors as new estimates')
    check(Number(await px.inputValue()) === 0, 'Smart preview changed a committed point')
    await smart.getByText('Next proposal').click()
    check(await file.inputValue() === 'dense1.hdf' && Number(await px.inputValue()) === 101,
      'Next proposal did not show the tracked point')
    await preview.uncheck()
    check(Number(await px.inputValue()) !== 101, 'Preview toggle did not restore the previous values')
    await preview.check()
    await smart.getByText('Clear preview').click()
    await file.selectOption('dense0.hdf')
    await reference.selectOption('disk')
    await smart.getByLabel('Smart-refra range').selectOption('all')
    await run.click()
    await smart.getByText('Save 32 new').waitFor()
    check(Number(await px.inputValue()) === 0, 'Disk fit replaced a committed point')
    await smart.getByText('Show fit').click()
    check(Number(await px.inputValue()) === 100, 'Cannot inspect the disk fit')
    await smart.getByText('Show saved').click()
    check(Number(await px.inputValue()) === 0, 'Cannot restore saved fit')
    await smart.getByText('Clear preview').click()
    await smart.locator('summary').click()
    const pan = tab.getByRole('slider', { name: 'Timeline position' })
    await pan.press('End')
    check((await blocks.first().getAttribute('title')).startsWith('dense20.hdf'), 'Slider did not pan')
    check(await file.inputValue() === 'dense0.hdf', 'Sliding changed the active file')
    check(await plot.locator('circle[fill="#22d3ee"]').count() === 0, 'Offscreen working value changed axis')
    await track.scrollIntoViewIfNeeded()
    const box = await track.boundingBox()
    const x = box.x + box.width / 2
    const y = box.y + 24
    await tab.mouse.move(x, y)
    await tab.mouse.down()
    await tab.mouse.move(x + box.width / 4, y, { steps: 5 })
    await tab.mouse.up()
    check(await file.inputValue() === 'dense0.hdf' && Number(await pan.inputValue()) < Number(await pan.getAttribute('max')), 'Drag selected a frame or failed to pan')
    await tab.mouse.wheel(0, -150)
    await tab.waitForFunction(() => document.querySelectorAll('.timeline-block').length < 21)
    await blocks.nth(1).click()
    check(await file.inputValue() !== 'dense0.hdf', 'Click after panning was ignored')
    await file.selectOption('dense40.hdf')
    await tab.locator('.timeline-block.selected').waitFor()
    check(await blocks.count() < 21, 'Changing frames reset the zoom')
    await tab.getByRole('button', { name: 'Show full timeline' }).click()
    check(await blocks.count() === 41 && await committed.count() === 9, 'Full range reset failed')
    await tab.getByRole('button', { name: 'Zoom in', exact: true }).click()
    await root.fill('/single')
    await root.press('Enter')
    await track.getByTitle(/dense1\.hdf/).waitFor()
    check(await blocks.count() === 1 && await blocks.first().evaluate(b => b.style.left === '50%'),
      'Single observation not centered after folder switch')
    check(await committed.count() === 0 && Number(await px.inputValue()) === 0,
      'An unrelated observing date was plotted or used for interpolation')
    await chart.getByText('No finite peaks').waitFor()
    check(await limits() === '0,0', 'Invalid range for a single channel')
    return 'Smart-refra, peak spectrum, range cursors, channels, solar guides, context, interpolation, dates, zoom and pan passed'
  } finally {
    release()
    await tab.close()
  }
}
